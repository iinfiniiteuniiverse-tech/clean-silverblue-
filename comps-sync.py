#!/usr/bin/python3
# Usage: ./comps-sync.py /path/to/comps-f37.xml.in
#
# Can both remove packages from the manifest which are not mentioned in comps,
# and add packages from comps.

import argparse
import re
import sys
import yaml
import libcomps

from dataclasses import dataclass, field


@dataclass
class DesktopEnvironment:
    """
    Represents a desktop environment configuration which could include
    contents of multiple groups and filter out specified packages.
    """

    groups: set[str] = field(default_factory=set)
    exclude_packages: set[str] = field(default_factory=set)

    @classmethod
    def from_dict(cls, obj: dict):
        """Create DesktopEnvironment object from deserialized yaml dict"""
        groups = set(obj.get("groups", []))
        exclude_packages = set(obj.get("exclude-packages", []))
        return cls(groups=groups, exclude_packages=exclude_packages)


@dataclass(order=True)
class Package():
    name: str
    type: int = libcomps.PACKAGE_TYPE_DEFAULT
    # restricts the package to the listed architectures if specified
    arch: set[str] = field(default_factory=set)
    # groups that require the package
    groups: set[str] = field(default_factory=set)

    def __str__(self):
        arches = ''
        if len(self.arch) > 0:
            arches = ', arch: ' + ', '.join(self.arch)
        groups = ''
        if len(self.groups) > 0:
            groups = ', groups: ' + ', '.join(self.groups)
        return f"{self.name} ({format_pkgtype(self.type)}{groups}{arches})"


class Dumper(yaml.SafeDumper):
    """Workaround for yaml/pyyaml#234 - preserve current indentation style"""

    def increase_indent(self, flow=False, *args, **kwargs):
        return super().increase_indent(flow=flow, indentless=False)


class Manifest():

    def __init__(self):
        self.includes = []
        self.packages = {}

    def add(self, pkgname, type, group=None):
        # try to update existing list entry
        if pkg := self.packages.get(pkgname, None):
            if group is not None:
                pkg.groups.add(group)
            if (pkg.type == libcomps.PACKAGE_TYPE_DEFAULT
                    and type == libcomps.PACKAGE_TYPE_MANDATORY):
                pkg.type = type
            return

        groups = set()
        if group is not None:
            groups.add(group)
        self.packages[pkgname] = Package(pkgname,
                                         type=type,
                                         arch=get_pkg_arches(pkgname),
                                         groups=groups)

    def compare(self, other):
        """Compare two manifests and return lists of added/removed entries"""
        added = []
        removed = []
        all_pkgnames = set(self.packages.keys()) | set(other.packages.keys())
        for name in all_pkgnames:
            pkg1 = self.packages.get(name, None)
            pkg2 = other.packages.get(name, None)
            if pkg1 is None:
                removed.append(pkg2)
            elif pkg2 is None:
                added.append(pkg1)
            elif pkg1.arch != pkg2.arch:
                # package architectures has changed,
                # treat this as a package list change
                added.append(pkg1)
                removed.append(pkg2)
        return added, removed

    def load(self, stream):
        """Load from yaml stream or string"""
        temp = yaml.safe_load(stream) or {}
        includes = temp.get('include', [])
        if isinstance(includes, str):
            includes = set([includes])

        packages = {pkg: set() for pkg in temp.get('packages', [])}
        for key, values in temp.items():
            if m := re.match(r'^packages-(\w+)$', key):
                for pkg in values:
                    packages.setdefault(pkg, set()).add(m[1])

        self.includes = includes
        self.packages = {
            name: Package(name, arch=arch, groups={'manifest'})
            for name, arch in packages.items()
        }

    def write(self, stream):
        # assemble temporary dict matching the treefile structure
        temp = {'packages': []}
        for pkg in sorted(self.packages.values()):
            if len(pkg.arch) > 0:
                for arch in pkg.arch:
                    temp.setdefault(f'packages-{arch}', []).append(pkg.name)
            else:
                temp['packages'].append(pkg.name)
        yaml.dump(temp, stream, Dumper=Dumper)


def fatal(msg):
    print(msg, file = sys.stderr)
    sys.exit(1)

def format_pkgtype(n):
    if n == libcomps.PACKAGE_TYPE_DEFAULT:
        return 'default'
    if n == libcomps.PACKAGE_TYPE_MANDATORY:
        return 'mandatory'
    if n == libcomps.PACKAGE_TYPE_OPTIONAL:
        return 'optional'
    if n == libcomps.PACKAGE_TYPE_CONDITIONAL:
        return 'conditional'
    assert False


def get_pkg_arches(pkgname):
    """lookup package architecture restrictions from arch_specific_list"""
    return set(
        (arch for arch, pkgs in comps_arch_specific_list.items() if pkgname in pkgs))


def write_manifest(fpath, pkgs, include=None):
    with open(fpath, 'w', encoding='UTF-8') as f:
        f.write("# DO NOT EDIT! This content is generated from comps-sync.py\n")
        if include is not None:
            f.write("include: {}\n".format(include))
        pkgs.write(f)
        print("Wrote {}".format(fpath))

parser = argparse.ArgumentParser()
parser.add_argument("--save", help="Write changes", action='store_true')
parser.add_argument("src", help="Source path")

args = parser.parse_args()

print("Syncing packages common to all desktops:")

base_pkgs_path = 'fedora-common-ostree-pkgs.yaml'
manifest = Manifest()
with open(base_pkgs_path, encoding='UTF-8') as f:
    manifest.load(f)

with open('comps-sync-exclude-list.yml', encoding='UTF-8') as f:
    doc = yaml.safe_load(f)
    comps_exclude_list = doc['exclude_list']
    comps_include_list = doc['include_list']
    comps_arch_specific_list = doc.get('arch_specific_list', {})
    comps_exclude_list_groups = doc['exclude_list_groups']
    comps_exclude_list_all = [re.compile(x) for x in doc['exclude_list_all_regexp']]

def is_exclude_listed(pkgname):
    for br in comps_exclude_list_all:
        if br.match(pkgname):
            return True
    return False

# Parse comps, and build up a set of all packages so we
# can find packages not listed in comps *at all*, beyond
# just the workstation environment.
comps = libcomps.Comps()
comps.fromxml_f(args.src)

# Parse the workstation-product environment, gathering
# default or mandatory packages.
ws_env_name = 'workstation-product-environment'
ws_ostree_name = 'workstation-ostree-support'
ws_environ = comps.environments[ws_env_name]
new_manifest = Manifest()
for gid in ws_environ.group_ids:
    group = comps.groups_match(id=gid.name)[0]
    if gid.name in comps_exclude_list_groups:
        continue
    exclude_list = comps_exclude_list.get(gid.name, set())
    for pkg in group.packages:
        pkgname = pkg.name
        if pkg.type not in (libcomps.PACKAGE_TYPE_DEFAULT,
                            libcomps.PACKAGE_TYPE_MANDATORY):
            continue
        if pkgname in exclude_list or is_exclude_listed(pkgname):
            continue
        new_manifest.add(pkgname, type=pkg.type, group=gid.name)

ws_ostree_pkgs = set()
for pkg in comps.groups_match(id=ws_ostree_name)[0].packages:
    if not is_exclude_listed(pkg.name):
        ws_ostree_pkgs.add(pkg.name)

ws_added, comps_unknown = new_manifest.compare(manifest)
# deal with the packages that should magically migrate from the old manifest
# while having no other reason to exist in the freshly generated one
comps_unknown = [
    x for x in comps_unknown
    if x.name not in comps_include_list and x.name not in ws_ostree_pkgs
]
# Look for packages in the manifest but not in comps at all
n_manifest_new = len(comps_unknown)
if n_manifest_new == 0:
    print("  - All manifest packages are already listed in comps.")
else:
    print("  - {} packages not in {}:".format(n_manifest_new, ws_env_name))
    for pkg in sorted(comps_unknown):
        print('    {}'.format(pkg))
        del manifest.packages[pkg.name]

# Look for packages in workstation but not in the manifest
n_comps_new = len(ws_added)
if n_comps_new == 0:
    print("  - All comps packages are already listed in manifest.")
else:
    print("  - {} packages not in manifest:".format(n_comps_new))
    for pkg in sorted(ws_added):
        print('    {}'.format(pkg))
        manifest.packages[pkg.name] = pkg

if (n_manifest_new > 0 or n_comps_new > 0) and args.save:
    write_manifest(base_pkgs_path, manifest)

# List of comps groups used for each desktop
with open('comps-sync-desktop-list.yml', encoding='UTF-8') as f:
    doc = yaml.safe_load(f)
    desktops_comps_groups = {
        name: DesktopEnvironment.from_dict(obj)
        for name, obj in doc.items() if obj is not None
    }

# Generate treefiles for all desktops
for desktop, conf in desktops_comps_groups.items():
    print()
    print("Syncing packages for {}:".format(desktop))

    manifest_path = '{}-desktop-pkgs.yaml'.format(desktop)
    manifest = Manifest()
    with open(manifest_path, encoding='UTF-8') as f:
        manifest.load(f)

    desktop_exclude_list = conf.exclude_packages

    # Filter packages in the comps groups associated with a given desktop using
    # the per group exclude_list comps_group_pkgs = set()
    new_manifest = Manifest()
    for group in conf.groups:
        group_exclude_list = comps_exclude_list.get(group, set())
        if group_exclude_list is None:
            group_exclude_list = set()
        for pkg in comps.groups_match(id=group)[0].packages:
            pkgname = pkg.name
            if (pkgname in desktop_exclude_list or pkgname in group_exclude_list
                    or is_exclude_listed(pkgname)):
                continue
            new_manifest.add(pkg.name, type=pkg.type, group=group)

    # Look for packages in the manifest but not in comps group
    desktop_pkgs_added, comps_unknown = new_manifest.compare(manifest)
    n_manifest_new = len(comps_unknown)
    if n_manifest_new == 0:
        print("  - All manifest packages are already listed in comps.")
    else:
        print("  - {} packages not in {} comps group:".format(n_manifest_new, desktop))
        for pkg in sorted(comps_unknown):
            print('    {}'.format(pkg))

    # Look for packages in comps but not in the manifest
    n_comps_new = len(desktop_pkgs_added)
    if n_comps_new == 0:
        print("  - All comps packages are already listed in manifest.")
    else:
        print("  - {} packages not in {} manifest:".format(n_comps_new, desktop))
        for pkg in sorted(desktop_pkgs_added):
            print('    {}'.format(pkg))

    # Update manifest
    if (n_manifest_new > 0 or n_comps_new > 0) and args.save:
        write_manifest(manifest_path, new_manifest, include="fedora-common-ostree.yaml")
