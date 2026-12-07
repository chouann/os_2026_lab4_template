# OS Lab 4 (2026) — File System

## 1. Overview

Implement the filesystem operations that connect ordinary Linux commands to the Virtual File System (VFS). The `osfs` kernel module stores files and directories in memory. Mounting it creates a fresh filesystem; unmounting it discards its data. No disk image or formatting tool is required. The seven steps below focus on `create`, `write`, `unlink`, and `mkdir`.

| Step | Idea | After this step you can… |
|---|---|---|
| 1-1 | Allocate an inode and add a directory entry | Create an empty file and handle a full directory without leaking resources |
| 1-2 | Update the parent and publish the inode through its dentry | List and reopen the new file with consistent metadata |
| 2-1 | Validate offsets, allocate a block, and copy user data | Write within one block, handle short writes, and append |
| 2-2 | Synchronize metadata and advance the file position | Perform consecutive writes and overwrite existing bytes |
| 3-1 | Remove and compact a directory entry | Delete a name without losing neighboring entries |
| 3-2 | Update links and timestamps; let eviction reclaim storage | Keep an unlinked file usable until its final open descriptor closes |
| 4-1 | Reuse creation with the directory type | Create subdirectories and propagate creation errors |

### Terms

| Term | Meaning in this project |
|---|---|
| VFS inode (`struct inode`) | The kernel's view of a file's type, size, links, timestamps, and allocated sectors |
| Private inode (`struct osfs_inode`) | The corresponding record in the osfs inode table, including its data block number |
| Dentry | The VFS object associating a name with an inode |
| Directory entry (`struct osfs_dir_entry`) | A filename and inode number stored in a directory's data block |
| Link count | The number of directory links to an inode; an open descriptor can keep an inode alive after this becomes zero |
| Eviction | Releasing the VFS inode; the provided eviction callback returns storage for an unlinked inode |

## 2. Grading

| Item | Steps | Checks | Points |
|---|---|---|---|
| Create files (osfs_create) | 1-1, 1-2 | 7 + 4 | 2 |
| Write files (osfs_write) | 2-1, 2-2 | 7 + 4 | 2 |
| Unlink files (osfs_unlink) | 3-1, 3-2 | 3 + 4 | 2 |
| Create directories  (osfs_mkdir) | 4-1 | 3 | 1 |
| **Total** | **7 steps** | **32** | **7** |

- Each step earns **1 point only if all its checks pass**; the output displays this as `1%`, totaling `7%`.
- Steps run one by one in the requested order, each on a fresh mount, and stop at their first failed check. Duplicate step selections run only once.
- Creation is a prerequisite for write and unlink fixtures; a failed fixture stops that step.

### Commands

```sh
./grade.sh                       # all steps
./grade.sh -v                    # all steps with individual check results
./grade.sh 3-1 --verbose         # one step with details
./grade.sh 1-1 2-2               # selected steps in this order
./grade.sh --check-config        # verify settings and checksum; no sudo
./grade.sh --help                # help; no sudo
NO_COLOR=1 ./grade.sh            # disable colors
```

Equivalent Makefile commands call the same script:

```sh
make grade                           # all steps
make grade VERBOSE=1                 # all steps with details
make grade STEP=3-1 VERBOSE=1        # one step with details
make grade STEP="1-1 2-2"            # selected steps
make grade STEP=--check-config       # verify settings and checksum
make grade STEP=--help               # same help as ./grade.sh --help
NO_COLOR=1 make grade                # disable colors
```

### Grader workflow

1. **Validate:** Check Linux, tools, the grader checksum, fixed settings, and that osfs is unloaded.
2. **Build:** Check for live mounts under the output paths, remove `build/` and `.grade/`, then build against the running kernel using fixed Kbuild arguments and the provided `Kbuild`. The Makefile's build recipe is not used. Log: `.grade/build.log`.
3. **Grade:** Load the module, prepare an isolated mount for each selected step, and run checks sequentially. Output contains `01 BUILD TIMELINE`, `02 CHECK DETAILS`, and `03 SCORE SUMMARY`.
4. **Clean up:** On exit, unmount the mounts and unload the module created by this run.

- `sudo` is used for module operations, mounts, Python checks, and removal of an old non-writable `.grade/`.
- Failed checks show expected/actual results, the function and TODO, and a suggestion. Exit status: `0` success, `1` failed checks, `2` setup/grader error.
- The 60-second per-step alarm cannot reliably interrupt kernel blocking. If the VM's kernel hangs or panics, reboot it.

### Grader integrity

- Do not modify `grade.sh`, anything in `tests/`, or the default grading constants in `include/osfs.h`.
- The checksum covers `grade.sh` followed by `tests/checks.py`. A mismatch stops grading; restore the official files rather than changing the expected checksum.

Grader checksum: `7092c30ec0de`

- **Demo**: run `./grade.sh` and TA will compare the checksum to see if it is the same as above.

## 3. Files and TODOs

```text
os_2026_lab4_template/                          
├── README.md                  requirements and usage
├── Makefile                   PROVIDED: manual commands and the grade wrapper
├── Kbuild                     PROVIDED: kernel module object list and include path
├── grade.sh                   (DON'T MODIFY) PROVIDED: grader => build, mount, grading, and cleanup driver
├── include/osfs.h             PROVIDED: shared structures, declarations, and fixed settings
├── src/
│   ├── osfs_init.c            PROVIDED: module registration and filesystem type
│   ├── super.c                PROVIDED: mount setup, filesystem statistics, and inode eviction
│   ├── inode.c                PROVIDED: inode lookup and allocation helpers
│   ├── dir.c                  YOUR WORK: create, unlink, mkdir; PROVIDED: lookup, iteration, rmdir;
│   └── file.c                 YOUR WORK: write; PROVIDED: read and attribute updates
└── tests/
    ├── checks.py              (DON'T MODIFY) PROVIDED: grader helper => run the 32 grading checks
    └── inspect_osfs.py        PROVIDED: optional metadata and directory inspection
```

Each `TODO` is tagged with its step, for example `/* TODO [1-1] ... */`. Find one step with `grep -n 'TODO \[1-1\]' src/*.c`.

Build products go in `build/`, including `build/osfs.ko`. The grader creates `.grade/` for its build log and isolated mount points. `mnt/` is the default mount point for manual use.

## 4. Setup

- Run this lab on Linux in a virtual machine or on a physical machine, with kernel module loading enabled, headers matching the running kernel, and sudo access.
- Kbuild is the kernel's build system. This project's `MO=` option places module output in `build/` and requires Linux 6.13 or later Kbuild. See the [external-module build documentation](https://docs.kernel.org/kbuild/modules.html).
- **Kernel APIs vary by release; you may need to adapt the VFS callbacks for your kernel version.**
- Use **Python 3.10+ with the standard library only**; no pip packages or conda are needed.

Install the tools in your Ubuntu VM, then check the kernel and Python versions:

```sh
sudo apt update
sudo apt install build-essential python3 "linux-headers-$(uname -r)"
uname -r
python3 --version
```

- Run the following commands from the project root containing `Makefile` and `Kbuild`.
- `make` uses `/lib/modules/$(uname -r)/build` by default.
- For compilation against another prepared kernel build directory: `make KDIR=/path/to/kernel/build`. The grader always uses the running kernel's headers.

### Recorded compilation versions

The module compiled successfully against the kernel headers listed below. The demo passed all checks on Linux kernel `7.0.0-44-generic`. Other kernel versions may require changes to the VFS callbacks when the version is out of the below range.

| Kernel headers | mkdir callback | Mount API | Inode handling |
|---|---|---|---|
| `6.14.0-37-generic` | Returns `int` | `.mount` / `mount_nodev()` | Legacy state access; `generic_delete_inode()` |
| `6.17.0-40-generic` | Returns `struct dentry *` | `.mount` / `mount_nodev()` | Legacy state access; `generic_delete_inode()` |
| `7.0.0-42-generic` | Returns `struct dentry *` | `fs_context` / `get_tree_nodev()` | Newer state access; `inode_just_drop()` |
| `7.0.0-44-generic` | Returns `struct dentry *` | `fs_context` / `get_tree_nodev()` | Newer state access; `inode_just_drop()` |

## 5. Compile, Load, and Mount

```sh
make all                       # compile build/osfs.ko; make does the same
make load                      # sudo insmod build/osfs.ko
make mount                     # create mnt/ and mount osfs there using sudo
```

| Other Command | Action | Uses sudo? |
|---|---|---|
| `make clean` | Clean build products | No |
| `make modinfo` | Show the compiled module's metadata | No |
| `make build` | Clean, compile, load, and mount | Yes |
| `make msg` | Show module status and recent osfs kernel messages | Yes, for dmesg |
| `make umount` | Unmount `mnt/` | Yes |
| `make unload` | Unload osfs | Yes |
| `make exit` | Unmount, then unload | Yes |

### Supported commands and operations in the mounted directory

The following commands use the registered osfs VFS operations or the noted VFS defaults. The table describes the completed implementation; the TODOs supply create, write, unlink, and mkdir. Lookup, read, directory iteration, attribute updates, and rmdir are provided.

| Action | Supported? | Implemented operation | Example |
|---|---|---|---|
| Create an empty file | Yes | `.create = osfs_create` | `sudo touch mnt/new` for a new name |
| List directory entries | Yes | `.iterate_shared = osfs_iterate` | `ls -li mnt` |
| Resolve and read a file | Yes | `.lookup = osfs_lookup`, `.read = osfs_read` | `cat mnt/message` |
| Create or replace file content | Yes | `.create`, `.setattr = osfs_setattr`, `.write = osfs_write` | `sudo bash -c 'printf hello > mnt/message'` |
| Append content | Yes | `.write = osfs_write`, handling `O_APPEND` | `sudo bash -c 'printf x >> mnt/message'` |
| Remove a filename | Yes | `.unlink = osfs_unlink` | `sudo rm mnt/message` |
| Create a directory | Yes | `.mkdir = osfs_mkdir` | `sudo mkdir mnt/subdir` |
| Remove an empty directory | Yes | `.rmdir = osfs_rmdir` | `sudo rmdir mnt/subdir` |
| Resize a regular file | Yes, up to 4096 bytes | `.setattr = osfs_setattr` | `sudo truncate -s 0 mnt/message` releases its data block |
| Change file permissions | Yes | `.setattr = osfs_setattr` | `sudo chmod 600 mnt/message` |
| Read inode metadata | Yes | VFS default `generic_fillattr()` reads the maintained VFS inode; no osfs `.getattr` | `stat mnt/message` |
| Read filesystem capacity | Yes | `.statfs = osfs_statfs` | `stat -f mnt` |
| Rename within osfs | No | No `.rename` callback | `sudo mv mnt/a mnt/b` is outside the supported operations |
| Create a hard link | No | No `.link` callback | `sudo ln mnt/a mnt/b` is unsupported |
| Create a symbolic link | No | No `.symlink` callback | `sudo ln -s a mnt/b` is unsupported |

>The mounted root belongs to root. Use `sudo bash -c` for redirection so the privileged shell opens the output file.

### Unmount and unload

Close open files and leave `mnt/` before cleanup. Unmount before unloading:

```sh
make umount
make unload
```

- After source changes, unmount and unload the old module before rebuilding and loading it again. Compiling alone does not replace the loaded module.

## 6. Filesystem Design

### Memory layout

osfs is an **in-memory filesystem**: it uses RAM to simulate filesystem storage, without a disk image or virtual block device. Each mount creates one zeroed, virtually contiguous `vmalloc()` region. The layout follows `struct osfs_sb_info` in `include/osfs.h` and the pointer assignments in `osfs_fill_super()`:

```text
+-----------------+--------------+--------------+-------------+-------------+
| superblock info | inode bitmap | block bitmap | inode table | data blocks |
+-----------------+--------------+--------------+-------------+-------------+
```

- **Superblock info (`struct osfs_sb_info`):** magic number, block size, inode/block counts, free counters, pointers to the four following regions, and `alloc_lock`.
- **Inode bitmap (`inode_bitmap`):** one bit per inode slot.
- **Block bitmap (`block_bitmap`):** one bit per data block. Both bitmaps use `1` for allocated and `0` for free; inode slot 0 is reserved even though its bit stays clear.
- **Inode table (`inode_table`):** 20 `struct osfs_inode` records containing metadata and a single data-block index, `i_block`. Each VFS inode's `i_private` points to its private record.
- **Data blocks (`data_blocks`):** 20 blocks of 4096 bytes. A directory stores `struct osfs_dir_entry` records; a regular file stores raw bytes.

### Default settings

Keep the defaults in `include/osfs.h` for grading.

- **Magic:** `OSFS_MAGIC = 0x051AB520`.
- **Block count:** `DATA_BLOCK_COUNT = 20`; the root directory uses block 0, leaving 19 free blocks on a fresh mount.
- **Inode count:** `INODE_COUNT = 20`; slot 0 is reserved and `ROOT_INODE = 1`, leaving slots 2–19 available (18 free inodes).
- **Block size / maximum file size:** `OSFS_BLOCK_SIZE = 4096`; each regular file uses at most one data block.
- **Filename limit:** `MAX_FILENAME_LEN = 255` bytes, excluding NUL.
- **Directory capacity:** 15 records per block; each record has `filename[256]` and a 4-byte `inode_no` (260 bytes total). `.` and `..` are emitted separately.
- **Allocation units:** private `osfs_inode.i_blocks` counts 4096-byte blocks; VFS `inode.i_blocks` uses 512-byte units, so one data block reports 8 units.
- **Each regular file uses at most one data block to keep the design simple.** So, `i_block` is a block index, not a pointer. 
 
### Storage behavior

- An empty regular file has no data block until a nonempty write or growth requires one; a new directory allocates one block immediately.
- A write crossing offset 4096 returns a short count; a nonempty write starting at or beyond 4096 returns `EFBIG`. An empty write returns zero without allocating.
- Unlink removes the name immediately; an open descriptor retains the data until the final reference closes and eviction reclaims its inode and block.
- A full directory or exhausted inode/block pool returns `ENOSPC`; `rmdir` rejects nonempty directories.
- Unmounting discards all data. Multi-block files and persistent disk storage are outside this lab's scope.

## 7. Requirements

Check names below match the topics in [tests/checks.py](tests/checks.py). See that file for exact comparisons and expected values.

### Requirement 1-1 — Allocate and insert a file (1 point)

- **Objective:** Validate the name, allocate and initialize the VFS and private inodes, and insert the new name into its parent's directory block.
- **Function:** `osfs_create()` in `src/dir.c`, TODO [1-1], STEP 2–4.

**Checks (7)**

1. Create an empty file
2. Account for the new empty file
3. Accept a 255-byte name
4. Reject a 256-byte name
5. Fill the remaining directory slots
6. Reject creation in a full directory
7. Preserve state after failed creation

### Requirement 1-2 — Publish the file (1 point)

- **Objective:** Update the parent's metadata and associate the new inode with the VFS dentry so the name can be used by later operations.
- **Function:** `osfs_create()` in `src/dir.c`, TODO [1-2], STEP 5–6.

**Checks (4)**

1. Create the file to inspect publication
2. Update parent directory metadata
3. List the new name once
4. Reopen the name and find the same inode

### Requirement 2-1 — Validate and copy a write (1 point)

- **Objective:** Validate the write position, limit the request to one block, allocate storage when needed, and copy bytes from user space.
- **Function:** `osfs_write()` in `src/file.c`, TODO [2-1], STEP 2–4.

**Checks (7)**

1. Prepare an empty file
2. Zero-length write does not allocate
3. Reject a negative write offset
4. Invalid buffer leaves the empty file unchanged
5. Reject a write starting at the block boundary
6. Short write at the block boundary
7. Append uses the end of the file

### Requirement 2-2 — Update write metadata (1 point)

- **Objective:** Record the allocated block, advance the write position, extend the size when needed, and update timestamps in both inode representations.
- **Function:** `osfs_write()` in `src/file.c`, TODO [2-2], STEP 5–6.

**Checks (4)**

1. Prepare a fresh file for metadata checks
2. Advance the position across two writes
3. Update size, allocation and times
4. Overwrite without shrinking or allocating another block

### Requirement 3-1 — Remove a directory entry (1 point)

- **Objective:** Find the target entry by name and inode number, compact the remaining entries, and reduce the parent directory's size.
- **Function:** `osfs_unlink()` in `src/dir.c`, TODO [3-1], STEP 1–2.

**Checks (3)**

1. Prepare three distinct files
2. Remove the middle entry
3. Keep surviving names and remove the deleted name

### Requirement 3-2 — Preserve open files and reclaim storage (1 point)

- **Objective:** Update link counts and timestamps after unlink. Keep data alive while an open descriptor still refers to it, and let the provided eviction callback reclaim storage after the final reference closes.
- **Function:** `osfs_unlink()` in `src/dir.c`, TODO [3-2], STEP 3–4.

**Checks (4)**

1. Prepare an open file with data
2. Update unlink link counts and timestamps
3. Retain data and allocation until close
4. Return the block and inode after close

### Requirement 4-1 — Create a directory (1 point)

- **Objective:** Call the shared creation routine with `S_IFDIR` and the requested permissions, and return its result using the callback signature for the target kernel.
- **Function:** `osfs_mkdir()` in `src/dir.c`, TODO [4-1].

**Checks (3)**

1. Create a subdirectory with the requested mode
2. Reject a duplicate mkdir without changing state
3. Reject mkdir in a full parent without changing state

## 8. Optional: Inspect Filesystem State

Run the tool on an already-mounted osfs to compare metadata before and after commands:

```sh
python3 tests/inspect_osfs.py mnt                      # root and immediate entries
python3 tests/inspect_osfs.py mnt --tree               # nested directories
python3 tests/inspect_osfs.py mnt message              # one file
python3 tests/inspect_osfs.py mnt subdir/child --json  # JSON output
```

- Reports inode metadata, filesystem capacity, and directory entries; no third-party Python packages are required.
- Does not create, write, delete, load, or mount. Use a readable path.

Example snapshot after creating `message` and writing data (paths and timestamps vary):

```
Path:  '/path/to/mnt'
Dentry name: 'mnt'
Mount: '/path/to/mnt'  Type: osfs  Source: 'none'

┌──────────────────────────────────────────────────┐  ┌───────────────────────────┐
│ Inode · stat (local time)                        │  │ Capacity · statvfs        │
├──────────────────────────────────────────────────┤  ├───────────────────────────┤
│ Inode                                          1 │  │ I/O block (bytes)    4096 │
├──────────────────────────────────────────────────┤  ├───────────────────────────┤
│ Type                                   directory │  │ Alloc. unit (bytes)  4096 │
├──────────────────────────────────────────────────┤  ├───────────────────────────┤
│ Mode                                        0755 │  │ Blocks total           20 │
├──────────────────────────────────────────────────┤  ├───────────────────────────┤
│ Links                                          2 │  │ Blocks free            18 │
├──────────────────────────────────────────────────┤  ├───────────────────────────┤
│ UID                                            0 │  │ Blocks available       18 │
├──────────────────────────────────────────────────┤  ├───────────────────────────┤
│ GID                                            0 │  │ Inodes total           19 │
├──────────────────────────────────────────────────┤  ├───────────────────────────┤
│ Size (bytes)                                 260 │  │ Inodes free            17 │
├──────────────────────────────────────────────────┤  ├───────────────────────────┤
│ Allocated (512 B)                              8 │  │ Max name (bytes)      255 │
├──────────────────────────────────────────────────┤  └───────────────────────────┘
│ Access             2026-12-07 23:58:05.450444965 │
├──────────────────────────────────────────────────┤
│ Modified           2026-12-07 23:58:33.791071177 │
├──────────────────────────────────────────────────┤
│ Changed            2026-12-07 23:58:33.791071177 │
└──────────────────────────────────────────────────┘

Directory entries
mnt/
└── message
```

## 9. References

- [Linux Kbuild: building external modules](https://docs.kernel.org/kbuild/modules.html)
- [simplefs](https://github.com/sysprog21/simplefs): another VFS implementation with a different storage layout.
