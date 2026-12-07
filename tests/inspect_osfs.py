"""Display metadata and capacity for an already-mounted osfs path."""

import argparse
from datetime import datetime
from itertools import zip_longest
import json
import os
from pathlib import Path
import stat
import subprocess


def inspect(mount, relative_path, recursive=False):
    """Collect the same snapshot for both output formats."""
    # Resolve symlinks before checking that the target stays in the mount.
    root = mount.resolve(strict=True)
    path = (root / relative_path).resolve(strict=True)
    if not path.is_relative_to(root):
        raise ValueError("the inspected path must be under the supplied mount")

    # Check the target's effective mount so a nested mount cannot pass.
    result = subprocess.run(
        ["findmnt", "--json", "--target", str(path), "--output",
         "TARGET,FSTYPE,SOURCE"],
        check=True, capture_output=True, text=True,
    )
    filesystems = json.loads(result.stdout).get("filesystems", [])
    if not filesystems:
        raise ValueError(f"no mount found for {path}")
    filesystem = filesystems[0]
    if filesystem["fstype"] != "osfs" or Path(filesystem["target"]) != root:
        raise ValueError(f"{root} must be the mount point of the inspected osfs")

    # stat describes one inode. statvfs describes the whole filesystem.
    metadata = os.stat(path)
    capacity = os.statvfs(path)
    tree = directory_tree(path, metadata.st_dev, recursive) if stat.S_ISDIR(metadata.st_mode) else None
    return {
        "path": str(path),
        "dentry_name": path.name or "/",
        "mount": filesystem,
        "stat": {
            "inode": metadata.st_ino,
            "type": "directory" if stat.S_ISDIR(metadata.st_mode) else "file",
            "mode": f"{stat.S_IMODE(metadata.st_mode):04o}",
            "links": metadata.st_nlink,
            "uid": metadata.st_uid,
            "gid": metadata.st_gid,
            "size_bytes": metadata.st_size,
            "allocated_512_byte_units": metadata.st_blocks,
            "atime_ns": metadata.st_atime_ns,
            "mtime_ns": metadata.st_mtime_ns,
            "ctime_ns": metadata.st_ctime_ns,
        },
        "statvfs": {
            "io_block_size_bytes": capacity.f_bsize,
            "allocation_unit_bytes": capacity.f_frsize,
            "total_blocks": capacity.f_blocks,
            "free_blocks": capacity.f_bfree,
            "available_blocks": capacity.f_bavail,
            "total_inodes": capacity.f_files,
            "free_inodes": capacity.f_ffree,
            "max_name_bytes": capacity.f_namemax,
        },
        "entries": [child["name"] for child in tree["children"]] if tree is not None else None,
        "tree": tree,
    }


def directory_tree(directory, device, recursive):
    """Collect names without following symbolic links or other devices."""
    visited = set()

    def visit(path):
        metadata = path.lstat()
        is_directory = stat.S_ISDIR(metadata.st_mode)
        node = {"name": path.name or "/", "directory": is_directory, "children": []}
        if not is_directory or metadata.st_dev != device:
            return node
        if metadata.st_ino not in visited and (recursive or path == directory):
            visited.add(metadata.st_ino)
            node["children"] = [visit(child) for child in sorted(path.iterdir())]
        return node

    return visit(directory)


def print_tree(node, prefix="", branch=""):
    # Escape control characters while preserving readable Unicode names.
    name = "".join(char if char.isprintable() else ascii(char)[1:-1]
                   for char in node["name"])
    suffix = "/" if node["directory"] and name != "/" else ""
    print(f"{prefix}{branch}{name}{suffix}")

    child_prefix = prefix
    if branch:
        child_prefix += "    " if branch == "└── " else "│   "
    for index, child in enumerate(node["children"]):
        marker = "└── " if index == len(node["children"]) - 1 else "├── "
        print_tree(child, child_prefix, marker)


def print_table(snapshot):
    """Display inode fields and filesystem capacity side by side."""
    mount = snapshot["mount"]
    print(f"Path:  {snapshot['path']!r}")
    print(f"Dentry name: {snapshot['dentry_name']!r}")
    print(f"Mount: {mount['target']!r}  Type: {mount['fstype']}  Source: {mount['source']!r}")
    print()

    inode_rows = [
        (label, snapshot["stat"][key])
        for key, label in (
            ("inode", "Inode"), ("type", "Type"), ("mode", "Mode"),
            ("links", "Links"), ("uid", "UID"), ("gid", "GID"),
            ("size_bytes", "Size (bytes)"),
            ("allocated_512_byte_units", "Allocated (512 B)"),
            ("atime_ns", "Access (ns)"), ("mtime_ns", "Modified (ns)"),
            ("ctime_ns", "Changed (ns)"),
        )
    ]
    fs_rows = [
        (label, snapshot["statvfs"][key])
        for key, label in (
            ("io_block_size_bytes", "I/O block (bytes)"),
            ("allocation_unit_bytes", "Alloc. unit (bytes)"),
            ("total_blocks", "Blocks total"), ("free_blocks", "Blocks free"),
            ("available_blocks", "Blocks available"),
            ("total_inodes", "Inodes total"), ("free_inodes", "Inodes free"),
            ("max_name_bytes", "Max name (bytes)"),
        )
    ]

    # Show local wall-clock time without rounding away the nanoseconds.
    for index in range(len(inode_rows) - 3, len(inode_rows)):
        label, timestamp = inode_rows[index]
        seconds, nanoseconds = divmod(timestamp, 1_000_000_000)
        local = datetime.fromtimestamp(seconds).astimezone()
        inode_rows[index] = (
            label.removesuffix(" (ns)"),
            f"{local:%Y-%m-%d %H:%M:%S}.{nanoseconds:09d}",
        )

    # Draw each table separately so the shorter one closes at its last row.
    def panel(title, rows):
        label_width = max(len(label) for label, _ in rows)
        value_width = max(len(str(value)) for _, value in rows)
        width = max(len(title), label_width + value_width + 2)
        rule = "─" * (width + 2)
        lines = [f"┌{rule}┐", f"│ {title:<{width}} │"]
        for label, value in rows:
            row = f"{label:<{label_width}}  {str(value):>{value_width}}"
            lines.extend((f"├{rule}┤", f"│ {row:<{width}} │"))
        lines.append(f"└{rule}┘")
        return lines

    left = panel("Inode · stat (local time)", inode_rows)
    right = panel("Capacity · statvfs", fs_rows)
    for left_line, right_line in zip_longest(left, right, fillvalue=""):
        print(f"{left_line:<{len(left[0])}}  {right_line}".rstrip())

    if snapshot["tree"] is not None:
        print()
        print("Directory entries")
        print_tree(snapshot["tree"])
        if not snapshot["tree"]["children"]:
            print("└── (empty)")


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Inspect an already-mounted osfs without creating, writing, or "
            "deleting files. The table shows inode metadata, filesystem "
            "capacity, and directory entries."
        ),
        epilog=(
            "Examples:\n"
            "  python3 tests/inspect_osfs.py mnt\n"
            "  python3 tests/inspect_osfs.py mnt --tree\n"
            "  python3 tests/inspect_osfs.py mnt a.txt\n"
            "  python3 tests/inspect_osfs.py mnt subdir/a.txt --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "mount", metavar="MOUNT", type=Path,
        help="directory where osfs is already mounted, such as mnt",
    )
    parser.add_argument(
        "path", metavar="PATH", nargs="?", default=Path("."), type=Path,
        help="file or directory relative to MOUNT (default: the mounted root)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="print JSON for scripts (default: side-by-side table)",
    )
    parser.add_argument(
        "--tree", action="store_true",
        help="expand nested directories (default: immediate entries only)",
    )
    args = parser.parse_args()
    try:
        snapshot = inspect(args.mount, args.path, args.tree)
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"ERROR: findmnt could not resolve the target mount: {error.stderr.strip()}\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"ERROR: {error}\n")
    if args.json:
        print(json.dumps(snapshot, indent=2))
    else:
        print_table(snapshot)


if __name__ == "__main__":
    main()
