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


def fatal(msg):
    print(msg, file = sys.stderr)
    sys.exit(1)

def format_pkgtype(n):
    if n == libcomps.PACKAGE_TYPE_DEFAULT:
        return 'default'
    if n == libcomps.PACKAGE_TYPE_MANDATORY:
        return 'mandatory'
    assert False


def get_pkg_arches(pkgname):
    """lookup package architecture restrictions from arch_specific_list"""
    return set(
        (arch for arch, pkgs in comps_arch_specific_list.items() if pkgname in pkgs))


def get_manifest_packages(manifest):
    manifest_packages = set(manifest['packages'])
    for key, pkgs in manifest.items():
        if re.match(r'packages-\w+$', key):
            manifest_packages.update(pkgs)
    return manifest_packages


def write_manifest(fpath, pkgs, include=None):
    with open(fpath, 'w', encoding='UTF-8') as f:
        f.write("# DO NOT EDIT! This content is generated from comps-sync.py\n")
        if include is not None:
            f.write("include: {}\n".format(include))

        doc = {'packages': []}
        for pkg in sorted(pkgs):
            arches = get_pkg_arches(pkg)
            if len(arches) > 0:
                for arch in arches:
                    doc.setdefault(f'packages-{arch}', []).append(pkg)
            else:
                doc['packages'].append(pkg)
        yaml.safe_dump(doc, f)
        print("Wrote {}".format(fpath))

parser = argparse.ArgumentParser()
parser.add_argument("--save", help="Write changes", action='store_true')
parser.add_argument("src", help="Source path")

args = parser.parse_args()

print("Syncing packages common to all desktops:")

base_pkgs_path = 'fedora-common-ostree-pkgs.yaml'
with open(base_pkgs_path, encoding='UTF-8') as f:
    manifest = yaml.safe_load(f)
manifest_packages = get_manifest_packages(manifest)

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
ws_pkgs = {}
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
        pkgdata = ws_pkgs.get(pkgname)
        if pkgdata is None:
            ws_pkgs[pkgname] = pkgdata = (pkg.type, set([gid.name]))
        if (pkgdata[0] == libcomps.PACKAGE_TYPE_DEFAULT and
            pkg.type == libcomps.PACKAGE_TYPE_MANDATORY):
            ws_pkgs[pkgname] = pkgdata = (pkg.type, pkgdata[1])
        pkgdata[1].add(gid.name)

ws_ostree_pkgs = set()
for pkg in comps.groups_match(id=ws_ostree_name)[0].packages:
    if not is_exclude_listed(pkg.name):
        ws_ostree_pkgs.add(pkg.name)

comps_unknown = set()
for pkg in manifest_packages:
    if (pkg not in comps_include_list and
        pkg not in ws_pkgs and
        pkg not in ws_ostree_pkgs):
        comps_unknown.add(pkg)

# Look for packages in the manifest but not in comps at all
n_manifest_new = len(comps_unknown)
if n_manifest_new == 0:
    print("  - All manifest packages are already listed in comps.")
else:
    print("  - {} packages not in {}:".format(n_manifest_new, ws_env_name))
    for pkg in sorted(comps_unknown):
        print('    {}'.format(pkg))
        manifest_packages.remove(pkg)

# Look for packages in workstation but not in the manifest
ws_added = {}
for (pkg,data) in ws_pkgs.items():
    if pkg not in manifest_packages:
        ws_added[pkg] = data
        manifest_packages.add(pkg)

n_comps_new = len(ws_added)
if n_comps_new == 0:
    print("  - All comps packages are already listed in manifest.")
else:
    print("  - {} packages not in manifest:".format(n_comps_new))
    for pkg in sorted(ws_added):
        (req, groups) = ws_added[pkg]
        print('    {} ({}, groups: {})'.format(pkg, format_pkgtype(req), ', '.join(groups)))

if (n_manifest_new > 0 or n_comps_new > 0) and args.save:
    write_manifest(base_pkgs_path, manifest_packages)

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
    with open(manifest_path, encoding='UTF-8') as f:
        manifest = yaml.safe_load(f)
    manifest_packages = get_manifest_packages(manifest)

    desktop_exclude_list = conf.exclude_packages

    # Filter packages in the comps groups associated with a given desktop using
    # the per group exclude_list comps_group_pkgs = set()
    comps_group_pkgs = set()
    for group in conf.groups:
        group_exclude_list = comps_exclude_list.get(group, set())
        if group_exclude_list is None:
            group_exclude_list = set()
        for pkg in comps.groups_match(id=group)[0].packages:
            pkgname = pkg.name
            if (pkgname in desktop_exclude_list or pkgname in group_exclude_list
                    or is_exclude_listed(pkgname)):
                continue
            comps_group_pkgs.add(pkg.name)

    # Look for packages in the manifest but not in comps group
    comps_unknown = set()
    for pkg in manifest_packages:
        if pkg not in comps_group_pkgs:
            comps_unknown.add(pkg)

    n_manifest_new = len(comps_unknown)
    if n_manifest_new == 0:
        print("  - All manifest packages are already listed in comps.")
    else:
        print("  - {} packages not in {} comps group:".format(n_manifest_new, desktop))
        for pkg in sorted(comps_unknown):
            print('    {}'.format(pkg))
            manifest_packages.remove(pkg)

    # Look for packages in comps but not in the manifest
    desktop_pkgs_added = set()
    for pkg in comps_group_pkgs:
        if pkg not in manifest_packages:
            desktop_pkgs_added.add(pkg)

    n_comps_new = len(desktop_pkgs_added)
    if n_comps_new == 0:
        print("  - All comps packages are already listed in manifest.")
    else:
        print("  - {} packages not in {} manifest:".format(n_comps_new, desktop))
        for pkg in sorted(desktop_pkgs_added):
            print('    {}'.format(pkg))
            manifest_packages.add(pkg)

    # Update manifest
    if (n_manifest_new > 0 or n_comps_new > 0) and args.save:
        write_manifest(manifest_path, manifest_packages, include="fedora-common-ostree.yaml")
