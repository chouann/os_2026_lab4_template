"""2026 OS Lab 4 Grader — osfs create, write, unlink, and mkdir.

DON'T MODIFY THIS FILE.

Run `./grade.sh` from the osfs project directory. Use
`python3 tests/checks.py --help` to view the internal arguments used by grade.sh.
"""

import argparse
from contextlib import ExitStack, contextmanager, redirect_stdout
import ctypes
from dataclasses import dataclass
import errno
from io import StringIO
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time


GREEN = "\033[92m"
RED = "\033[91m"
ORANGE = "\033[38;5;208m"
CYAN = "\033[96m"
YELLOW = "\033[93m"
RESET = "\033[0m"
PASS = "PASS"
FAIL = "FAIL"
ERROR = "ERROR"
USE_COLOR = (
    sys.stdout.isatty() and os.environ.get("TERM", "dumb") != "dumb"
    and not os.environ.get("NO_COLOR")
)

STEP_PASSED = 0
STEP_FAILED = 1
STEP_ERROR = 2
STEP_LABELS = {STEP_PASSED: (PASS, GREEN), STEP_FAILED: (FAIL, RED), STEP_ERROR: (ERROR, RED)}
STEP_TIMEOUT = 60


def status_label(label, color):
    if USE_COLOR:
        return f"{color}{label}{RESET}"
    return label


@dataclass(frozen=True)
class Config:
    """Grading constants supplied by grade.sh after checking the header."""

    block_size: int
    inode_count: int
    block_count: int
    max_name: int

    @property
    def dirent_size(self):
        # A fixed 256-byte filename buffer (including NUL) and a uint32_t inode number.
        return self.max_name + 1 + 4


def check_mount(root, config):
    magic = subprocess.run(
        ["stat", "-f", "-c", "%t", "--", str(root)],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    stats = os.statvfs(root)
    actual = (magic, stats.f_frsize, stats.f_blocks, stats.f_files, stats.f_namemax)
    expected = ("51ab520", config.block_size, config.block_count,
                config.inode_count - 1, config.max_name)
    if actual != expected:
        raise ValueError(
            f"mounted filesystem settings (magic, block size, blocks, inodes, "
            f"name length): expected {expected}, found {actual}"
        )


def free_space(root):
    stats = os.statvfs(root)
    return stats.f_bfree, stats.f_ffree


def check_valid(root, config):
    """Check the mounted configuration and the clean-root baseline."""
    result = subprocess.run(
        ["findmnt", "-n", "-o", "FSTYPE", "--mountpoint", str(root)],
        text=True, capture_output=True,
    )
    if result.returncode or result.stdout.strip() != "osfs":
        raise ValueError(f"{root} is not an osfs mount point")
    check_mount(root, config)
    expected = (config.block_count - 1, config.inode_count - 2)
    actual = free_space(root)
    if actual != expected or os.listdir(root):
        raise ValueError(
            f"{root} must be a fresh osfs mount with free capacity "
            f"(blocks, inodes) {expected}, found {actual}"
        )


class CheckFailed(Exception):
    """Stop the current grading step after its first failed check."""


class Report:
    def __init__(self, step, function, verbose):
        self.step = step
        self.function = function
        self.verbose = verbose
        self.check_number = 0
        self.passed = 0

    @contextmanager
    def test(self, topic, expected, suggestion):
        """Catch syscall failures anywhere in the check, including before comparison."""
        self.check_number += 1
        compared = False

        def compare(actual):
            nonlocal compared
            compared = True
            if actual != expected:
                self.print_failure(topic, expected, actual, suggestion)
                raise CheckFailed

        try:
            yield compare
        except OSError as error:
            self.print_operation_failure(topic, expected, error, suggestion)
            raise CheckFailed from error
        if not compared:
            raise RuntimeError(f"Check {self.check_number} did not compare a result: {topic}")
        self.passed += 1
        if self.verbose:
            print(f"  {status_label(PASS, GREEN)}  Check {self.check_number} — {topic}")

    def print_operation_failure(self, topic, expected, error, suggestion):
        name = errno.errorcode.get(error.errno, error.errno)
        actual = f"{name}: {error.strerror or error}"
        if error.filename is not None:
            actual += f" (path: {error.filename!s})"
        self.print_failure(topic, expected, actual, suggestion, "operation failed")

    def print_failure(self, topic, expected, actual, suggestion, reason="result mismatch"):
        print(f"  {status_label(FAIL, RED)}  Check {self.check_number} — {topic} [{reason}]")
        print(f"        Review: {self.function}() / TODO [{self.step}]")
        print(f"        Expected output: {expected!r}")
        print(f"        Your output: {actual!r}")
        print(f"        Suggestion: {suggestion}")


def create(path):
    return os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)


def examine_1_1(root, report, config):
    # Topic: Create an empty file.
    # Description: Create a short, ordinary filename and inspect the returned descriptor.
    # Expected: An empty regular file with mode 0600 and one hard link.
    with report.test("Create an empty file", ("regular file", 0, "0600", 1),
                     "Check the new file's type, size, permissions and link count.") as compare:
        baseline = free_space(root)
        fd = create(root / "empty")
        try:
            metadata = os.fstat(fd)
        finally:
            os.close(fd)
        kind = "regular file" if stat.S_ISREG(metadata.st_mode) else "other"
        compare((kind, metadata.st_size, f"{stat.S_IMODE(metadata.st_mode):04o}", metadata.st_nlink))

    # Topic: Account for the empty file.
    # Description: Compare free blocks and inodes before and after creation.
    # Expected: No change in free blocks, one fewer free inode.
    with report.test("Account for the new empty file", (0, -1),
                     "Reserve one inode without allocating a data block for an empty file.") as compare:
        blocks, inodes = free_space(root)
        compare((blocks - baseline[0], inodes - baseline[1]))

    # Topic: Accept the longest valid filename.
    # Description: Create a file with a name exactly at the configured name limit.
    # Expected: A descriptor is returned and can be closed normally.
    with report.test(f"Accept a {config.max_name}-byte name", "file opened and closed",
                     "Allow names that are exactly at the maximum allowed length.") as compare:
        os.close(create(root / ("a" * config.max_name)))
        compare("file opened and closed")

    # Topic: Reject an overlong name.
    # Description: Try to create a file with a 256-byte name.
    # Expected: The create operation returns ENAMETOOLONG.
    with report.test(f"Reject a {config.max_name + 1}-byte name", "ENAMETOOLONG",
                     "Check the maximum allowed filename length.") as compare:
        try:
            fd = create(root / ("b" * (config.max_name + 1)))
        except OSError as error:
            compare(errno.errorcode.get(error.errno, error.errno))
        else:
            os.close(fd)
            compare("file was created")

    # Topic: Fill the directory.
    # Description: Create enough empty files to occupy every remaining directory slot.
    # Expected: Creation succeeds until the calculated directory capacity is reached.
    capacity = config.block_size // config.dirent_size
    with report.test("Fill the remaining directory slots", capacity - 2,
                     "Check that the directory accepts every entry up to capacity.") as compare:
        for i in range(capacity - 2):
            os.close(create(root / f"file-{i}"))
        compare(len(os.listdir(root)) - 2)

    # Topic: Reject creation in a full directory.
    # Description: Attempt one more creation after all directory slots are in use.
    # Expected: The create operation returns ENOSPC.
    with report.test("Reject creation in a full directory", "ENOSPC",
                     "Check available directory slots before publishing the new name.") as compare:
        before_space = free_space(root)
        before_entries = sorted(os.listdir(root))
        try:
            fd = create(root / "overflow")
        except OSError as error:
            compare(errno.errorcode.get(error.errno, error.errno))
        else:
            os.close(fd)
            compare("file was created")

    # Topic: Preserve directory and capacity after failed creation.
    # Description: Compare free space and names with the snapshot from before the attempt.
    # Expected: The free block and inode counts and the directory names are unchanged.
    with report.test("Preserve state after failed creation", (before_space, before_entries),
                     "Return any resources reserved by the failed create and preserve existing names.") as compare:
        compare((free_space(root), sorted(os.listdir(root))))


def examine_1_2(root, report, config):
    path = root / "published"

    # Topic: Publish a new regular file.
    # Description: Create a file, record its inode, and close the descriptor.
    # Expected: Create returns a descriptor that can be inspected and closed.
    with report.test("Create the file to inspect publication", "file opened and closed",
                     "Check that normal creation returns an open descriptor.") as compare:
        parent_before = os.stat(root)
        time.sleep(0.05)  # Allow coarse kernel timestamps to advance.
        fd = create(path)
        try:
            inode_number = os.fstat(fd).st_ino
        finally:
            os.close(fd)
        compare("file opened and closed")

    # Topic: Update the parent directory metadata.
    # Description: Compare the parent inode's size, links, and timestamps after creation.
    # Expected: One additional directory record, unchanged links, and updated mtime and ctime.
    with report.test("Update parent directory metadata", (config.dirent_size, 0, True, True),
                     "Check the parent's size, link count, mtime, and ctime after adding the file.") as compare:
        parent_after = os.stat(root)
        compare((parent_after.st_size - parent_before.st_size,
                 parent_after.st_nlink - parent_before.st_nlink,
                 parent_after.st_mtime_ns != parent_before.st_mtime_ns,
                 parent_after.st_ctime_ns != parent_before.st_ctime_ns))

    # Topic: List the new name once.
    # Description: Enumerate the parent directory and count matching names.
    # Expected: The new name appears exactly once.
    with report.test("List the new name once", 1,
                     "Check that creation adds exactly one visible directory entry.") as compare:
        compare(os.listdir(root).count(path.name))

    # Topic: Reopen the new file by name.
    # Description: Open the same path again and inspect the returned inode number.
    # Expected: The inode number matches the original descriptor.
    with report.test("Reopen the name and find the same inode", inode_number,
                     "Check that the published name resolves to the inode originally created.") as compare:
        fd = os.open(path, os.O_RDONLY)
        try:
            reopened_inode = os.fstat(fd).st_ino
        finally:
            os.close(fd)
        compare(reopened_inode)


def examine_2_1(root, report, config):
    with ExitStack() as files:
        # Topic: Prepare a new empty file for the write checks.
        # Description: Create a fixture on this step's own mount.
        # Expected: A valid descriptor for an empty file.
        with report.test("Prepare an empty file", 0,
                         "Check that create can supply an empty file for the write tests.") as compare:
            fd = create(root / "boundary")
            files.callback(os.close, fd)
            compare(os.fstat(fd).st_size)

        # Topic: Write zero bytes to an empty file.
        # Description: Write an empty buffer and compare the free block count.
        # Expected: Zero bytes written and no change in free blocks.
        with report.test("Zero-length write does not allocate", (0, 0),
                         "Return zero for an empty write before reserving a block.") as compare:
            before = free_space(root)[0]
            written = os.write(fd, b"")
            compare((written, free_space(root)[0] - before))

        # Topic: Reject a negative file offset.
        # Description: Call pwrite at -1 and check that the empty file is unchanged.
        # Expected: EINVAL, no new block, size zero and unchanged file position.
        with report.test("Reject a negative write offset", ("EINVAL", 0, 0, 0),
                         "Reject negative positions without modifying the file.") as compare:
            before = free_space(root)[0]
            try:
                status = os.pwrite(fd, b"A", -1)
            except OSError as error:
                status = errno.errorcode.get(error.errno, error.errno)
            compare((status, free_space(root)[0] - before, os.fstat(fd).st_size,
                     os.lseek(fd, 0, os.SEEK_CUR)))

        # Topic: Reject an inaccessible input buffer.
        # Description: Use libc write with a null pointer and a nonzero length.
        # Expected: EFAULT, with the free block count and file size unchanged.
        with report.test("Invalid buffer leaves the empty file unchanged", ("EFAULT", 0, 0),
                         "Report a failed user copy and release any newly reserved block.") as compare:
            before = free_space(root)[0]
            write = ctypes.CDLL(None, use_errno=True).write
            write.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t)
            write.restype = ctypes.c_ssize_t
            ctypes.set_errno(0)
            result = write(fd, None, 1)
            status = errno.errorcode.get(ctypes.get_errno(), "unknown errno") if result < 0 else result
            compare((status, free_space(root)[0] - before, os.fstat(fd).st_size))

        # Topic: Reject a nonempty write starting outside an empty file's block.
        # Description: Attempt a write at the first offset outside the block before allocating one.
        # Expected: EFBIG, no new block, and size zero.
        with report.test("Reject a write starting at the block boundary", ("EFBIG", 0, 0),
                         "Check the starting offset before allocating or copying.") as compare:
            before = free_space(root)[0]
            try:
                status = os.pwrite(fd, b"C", config.block_size)
            except OSError as error:
                status = errno.errorcode.get(error.errno, error.errno)
            compare((status, free_space(root)[0] - before, os.fstat(fd).st_size))

        # Topic: Clip a write that crosses the block boundary.
        # Description: Write two bytes starting at the last byte of an empty file's block.
        # Expected: One byte at the requested offset and one data block consumed.
        with report.test("Short write at the block boundary", (1, b"A", -1),
                         "Limit the request to the bytes left in the block and allocate only one block.") as compare:
            before = free_space(root)[0]
            written = os.pwrite(fd, b"AB", config.block_size - 1)
            compare((written, os.pread(fd, 1, config.block_size - 1),
                     free_space(root)[0] - before))

        # Topic: Append to a file regardless of its descriptor position.
        # Description: Write a prefix, reopen with O_APPEND, seek to zero, and append.
        # Expected: The appended byte follows the original prefix.
        with report.test("Append uses the end of the file", (1, 1, b"AB"),
                         "Use the file size as the write offset when O_APPEND is set.") as compare:
            path = root / "append"
            prefix_fd = create(path)
            files.callback(os.close, prefix_fd)
            first = os.write(prefix_fd, b"A")
            append_fd = os.open(path, os.O_RDWR | os.O_APPEND)
            files.callback(os.close, append_fd)
            os.lseek(append_fd, 0, os.SEEK_SET)
            second = os.write(append_fd, b"B")
            compare((first, second, os.pread(append_fd, 2, 0)))


def examine_2_2(root, report, config):
    with ExitStack() as files:
        # Topic: Prepare a new empty file for metadata checks.
        # Description: Create and snapshot the fixture on this step's own mount.
        # Expected: Zero bytes and zero allocated sectors.
        with report.test("Prepare a fresh file for metadata checks", (0, 0),
                         "Check that create supplies an empty file with no data block.") as compare:
            fd = create(root / "metadata")
            files.callback(os.close, fd)
            before = os.fstat(fd)
            compare((before.st_size, before.st_blocks))

        # Topic: Advance the descriptor after sequential writes.
        # Description: Write two buffers to the same descriptor and inspect its position.
        # Expected: The return counts and final position match the data written.
        time.sleep(0.05)  # Allow coarse kernel timestamps to advance.
        with report.test("Advance the position across two writes", (2, 3, 5, b"hello"),
                         "Advance by the bytes written and make the combined data readable.") as compare:
            first = os.write(fd, b"he")
            second = os.write(fd, b"llo")
            compare((first, second, os.lseek(fd, 0, os.SEEK_CUR), os.pread(fd, 5, 0)))

        # Topic: Update file size, allocated sectors, and timestamps.
        # Description: Inspect the file after two nonempty writes.
        # Expected: Five bytes, one block measured in 512-byte units, and newer timestamps.
        with report.test("Update size, allocation and times", (5, config.block_size // 512, True, True),
                         "Synchronize visible file metadata after a successful write.") as compare:
            after = os.fstat(fd)
            compare((after.st_size, after.st_blocks,
                     after.st_mtime_ns != before.st_mtime_ns,
                     after.st_ctime_ns != before.st_ctime_ns))

        # Topic: Overwrite existing bytes without shrinking the file.
        # Description: Write at an explicit offset and inspect content, size and descriptor position.
        # Expected: Only the requested bytes change; size, position and free blocks stay the same.
        with report.test("Overwrite without shrinking or allocating another block",
                         (2, b"hABlo", 5, 5, 0),
                         "Reuse the existing block and preserve size for an in-place overwrite.") as compare:
            before_blocks = free_space(root)[0]
            written = os.pwrite(fd, b"AB", 1)
            compare((written, os.pread(fd, 5, 0), os.fstat(fd).st_size,
                     os.lseek(fd, 0, os.SEEK_CUR), free_space(root)[0] - before_blocks))


def examine_3_1(root, report, config):
    # Topic: Prepare three entries in insertion order.
    # Description: Create three empty files and record their inode numbers.
    # Expected: All three names refer to distinct inodes.
    with report.test("Prepare three distinct files", 3,
                     "Check that create allocates a separate inode for each file.") as compare:
        inodes = {}
        for name in ("a", "b", "c"):
            fd = create(root / name)
            try:
                inodes[name] = os.fstat(fd).st_ino
            finally:
                os.close(fd)
        compare(len(set(inodes.values())))

    # Topic: Remove the middle entry and shrink the parent.
    # Description: Unlink b from the middle of the directory record array.
    # Expected: The parent is one record smaller and lists only a and c.
    with report.test("Remove the middle entry", (-config.dirent_size, ["a", "c"]),
                     "Remove just the matching entry, keep the later entries and update directory size.") as compare:
        before = os.stat(root).st_size
        os.unlink(root / "b")
        compare((os.stat(root).st_size - before, sorted(os.listdir(root))))

    # Topic: Verify name lookup after removal.
    # Description: Look up all three former names after deleting b.
    # Expected: b returns ENOENT and the two surviving names keep their inode numbers.
    expected = ("ENOENT", inodes["a"], inodes["c"])
    with report.test("Keep surviving names and remove the deleted name", expected,
                     "Check that moving directory records preserves the other files' names and inodes.") as compare:
        try:
            removed = os.stat(root / "b").st_ino
        except OSError as error:
            removed = errno.errorcode.get(error.errno, error.errno)
        compare((removed, os.stat(root / "a").st_ino, os.stat(root / "c").st_ino))


def examine_3_2(root, report, config):
    path = root / "open-file"
    payload = b"osfs"
    with ExitStack() as files:
        # Topic: Prepare an open file with one allocated block.
        # Description: Create and write the fixture, keeping its descriptor open.
        # Expected: The entire payload is written and the file has one link.
        with report.test("Prepare an open file with data", (len(payload), 1),
                         "Check the create and write prerequisites for the unlink test.") as compare:
            fd = create(path)
            files.callback(os.close, fd)
            written = os.write(fd, payload)
            target_before = os.fstat(fd)
            compare((written, target_before.st_nlink))

        # Topic: Drop the file's link and update timestamps.
        # Description: Unlink the file and inspect the parent and the open descriptor.
        # Expected: The target has no links, the parent link count stays unchanged, and all three times change.
        expected = (0, 0, True, True, True)
        with report.test("Update unlink link counts and timestamps", expected,
                         "Drop the file link and update the parent's times and the file's ctime.") as compare:
            parent_before = os.stat(root)
            held_capacity = free_space(root)
            time.sleep(0.05)  # Allow coarse kernel timestamps to advance.
            os.unlink(path)
            parent_after = os.stat(root)
            target_after = os.fstat(fd)
            compare((target_after.st_nlink, parent_after.st_nlink - parent_before.st_nlink,
                     parent_after.st_mtime_ns != parent_before.st_mtime_ns,
                     parent_after.st_ctime_ns != parent_before.st_ctime_ns,
                     target_after.st_ctime_ns != target_before.st_ctime_ns))

        # Topic: Keep the unlinked file usable through its descriptor.
        # Description: Read the same descriptor and inspect the free counts before closing it.
        # Expected: The original data is readable and the inode and block are still reserved.
        with report.test("Retain data and allocation until close", (payload, held_capacity),
                         "Keep the inode and data block while an open descriptor still refers to them.") as compare:
            compare((os.pread(fd, len(payload), 0), free_space(root)))

    # Topic: Reclaim the unlinked file after the last reference closes.
    # Description: Compare free counts now that ExitStack has closed the last descriptor.
    # Expected: One more free block and one more free inode.
    with report.test("Return the block and inode after close", (1, 1),
                     "Make sure the target's link count reaches zero so eviction can reclaim it.") as compare:
        blocks, inodes = free_space(root)
        compare((blocks - held_capacity[0], inodes - held_capacity[1]))


def examine_4_1(root, report, config):
    path = root / "subdir"

    # Topic: Create an empty child directory with the requested permissions.
    # Description: Create a subdirectory and inspect its inode instead of opening it as a regular file.
    # Expected: A directory with mode 0750 and no stored entries.
    with report.test("Create a subdirectory with the requested mode", (True, "0750", []),
                     "Pass the directory type and requested permissions to the shared create operation.") as compare:
        os.mkdir(path, 0o750)
        child = os.stat(path)
        compare((stat.S_ISDIR(child.st_mode), f"{stat.S_IMODE(child.st_mode):04o}", os.listdir(path)))

    # Topic: Report a duplicate directory name as an error.
    # Description: Repeat mkdir on the same path and compare the inode and capacity.
    # Expected: EEXIST and no change to the directory or free space.
    with report.test("Reject a duplicate mkdir without changing state", ("EEXIST", True, True),
                     "Return the creation error and preserve the existing directory.") as compare:
        before = free_space(root)
        try:
            os.mkdir(path, 0o700)
        except OSError as error:
            status = errno.errorcode.get(error.errno, error.errno)
        else:
            status = "directory was created"
        existing = os.stat(path)
        compare((status, existing.st_ino == child.st_ino and existing.st_mode == child.st_mode, free_space(root) == before))

    # Topic: Propagate the mkdir error from a full parent directory.
    # Description: Fill the parent and try a new directory name while free resources remain.
    # Expected: ENOSPC and the same free capacity and directory entries.
    with report.test("Reject mkdir in a full parent without changing state", ("ENOSPC", True, True),
                     "Propagate the shared create error through the mkdir callback.") as compare:
        capacity = config.block_size // config.dirent_size
        for index in range(capacity - 1):
            os.mkdir(root / f"dir-{index}", 0o750)
        before = free_space(root)
        entries = sorted(os.listdir(root))
        try:
            os.mkdir(root / "overflow", 0o750)
        except OSError as error:
            status = errno.errorcode.get(error.errno, error.errno)
        else:
            status = "directory was created"
        compare((status, free_space(root) == before, sorted(os.listdir(root)) == entries))


def examine_1(root, report, config):
    match report.step:
        case "1-1":
            examine_1_1(root, report, config)
        case "1-2":
            examine_1_2(root, report, config)
        case _:
            raise ValueError(f"unexpected create step: {report.step}")


def examine_2(root, report, config):
    match report.step:
        case "2-1":
            examine_2_1(root, report, config)
        case "2-2":
            examine_2_2(root, report, config)
        case _:
            raise ValueError(f"unexpected write step: {report.step}")


def examine_3(root, report, config):
    match report.step:
        case "3-1":
            examine_3_1(root, report, config)
        case "3-2":
            examine_3_2(root, report, config)
        case _:
            raise ValueError(f"unexpected unlink step: {report.step}")


EXAMINERS = {
    # Step: (topic, examiner, required checks).
    "1-1": ("osfs_create", examine_1, 7),
    "1-2": ("osfs_create", examine_1, 4),
    "2-1": ("osfs_write", examine_2, 7),
    "2-2": ("osfs_write", examine_2, 4),
    "3-1": ("osfs_unlink", examine_3, 3),
    "3-2": ("osfs_unlink", examine_3, 4),
    "4-1": ("osfs_mkdir", examine_4_1, 3),
}


class StepTimedOut(Exception):
    """Stop the current step when its alarm goes off."""


def on_step_timeout(_signum, _frame):
    raise StepTimedOut


def run_step(step, root, config, verbose):
    topic, examine, total = EXAMINERS[step]
    report = Report(step, topic, verbose)
    previous_handler = signal.signal(signal.SIGALRM, on_step_timeout)
    try:
        signal.alarm(STEP_TIMEOUT)
        try:
            root = root.resolve(strict=True)
            check_valid(root, config)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(f"  {status_label(ERROR, RED)}  Mount validation — {error}")
            return STEP_ERROR, report.passed
        examine(root, report, config)
    except StepTimedOut:
        print(f"  {status_label(ERROR, RED)}  Exceeded the {STEP_TIMEOUT}-second limit")
        return STEP_ERROR, report.passed
    except CheckFailed:
        return STEP_FAILED, report.passed
    except OSError as error:
        report.check_number += 1
        report.print_operation_failure(
            "Read or close the test fixture", "operation succeeds", error,
            "Check the test file and the mount's state.",
        )
        return STEP_FAILED, report.passed
    except Exception as error:
        print(f"  {status_label(ERROR, RED)}  checks.py — {type(error).__name__}: {error}")
        return STEP_ERROR, report.passed
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous_handler)

    if report.passed != total:
        print(f"  {status_label(ERROR, RED)}  checks.py ran {report.passed}/{total} required checks")
        return STEP_ERROR, report.passed
    return STEP_PASSED, report.passed


def print_score_table(rows, totals):
    headers = ("Step", "Operation", "Checks", "Score")
    # Measure plain text so ANSI color sequences do not affect the borders.
    cells = [(*values[:-1], f"{values[-1]} {label}") for values, label, _ in rows]
    cells.append(totals)
    widths = [max(map(len, column)) for column in zip(headers, *cells)]
    border = "  +" + "+".join("-" * (width + 2) for width in widths) + "+"

    def print_row(values, label="", color="", *, highlight=False):
        padded = [value.ljust(width) for value, width in zip(values, widths)]
        padded[2] = values[2].rjust(widths[2])
        if label:
            score = f"{values[-1]} "
            padding = " " * (widths[-1] - len(score) - len(label))
            padded[-1] = f"{score}{status_label(label, color)}{padding}"
        if highlight:
            for index, value in enumerate(values):
                if value:
                    padded[index] = padded[index].replace(value, status_label(value, YELLOW), 1)
        print("  | " + " | ".join(padded) + " |")

    print(border)
    print_row(headers)
    print(border)
    for values, label, color in rows:
        print_row(values, label, color)
    print(border)
    print_row(totals, highlight=True)
    print(border)


def main():
    arguments = sys.argv[1:]
    list_steps = arguments[:1] == ["--list-steps"]
    parser = argparse.ArgumentParser(
        prog="./grade.sh", usage="%(prog)s [-v|--verbose] [STEP ...]",
        description="2026 OS Lab 4 grader. Run as a regular user; the grader requests sudo.",
        epilog="Use ./grade.sh --check-config to verify settings and checksum without sudo.",
        add_help=not list_steps, allow_abbrev=False,
    )
    parser.add_argument("steps", nargs="*", metavar="STEP",
                        help=f"choose from {', '.join(EXAMINERS)}; omit to run all")
    parser.add_argument("-v", "--verbose", action="store_true", help="show the topic and result of every executed check")
    if not list_steps:
        parser.add_argument("--mount-dir", type=Path, required=True, help=argparse.SUPPRESS)
        parser.add_argument("--grader-checksum", required=True, help=argparse.SUPPRESS)
        parser.add_argument("--config", nargs=4, type=int, required=True, help=argparse.SUPPRESS)
        parser.add_argument("--mount-failed", action="append", default=[], help=argparse.SUPPRESS)
    args = parser.parse_intermixed_args(arguments[1:] if list_steps else arguments)
    for step in args.steps:
        if step not in EXAMINERS:
            parser.error(f"unknown step {step!r}")
    steps = list(dict.fromkeys(args.steps or EXAMINERS))
    if list_steps:
        print(*steps, sep="\n")
        return STEP_PASSED

    expected_checksum = os.environ.get("GRADER_EXPECTED_CHECKSUM", "")
    if not re.fullmatch(r"[0-9a-f]{12}", expected_checksum) or args.grader_checksum != expected_checksum:
        parser.exit(STEP_ERROR, f"{status_label(FAIL, RED)}  Grader checksum mismatch. Run the official grade.sh.\n")

    config = Config(*args.config)
    os.umask(0o022)
    rows = []
    overall = score = passed_checks = total_checks = 0
    print(f"\n  {status_label('02  CHECK DETAILS', CYAN)}")
    for step in steps:
        topic, _, total = EXAMINERS[step]
        root = args.mount_dir / f"mnt-{step}"
        details = StringIO()
        if step in args.mount_failed:
            status, passed = STEP_ERROR, 0
            label, color = ERROR, ORANGE
            print(f"  {status_label(label, color)}  grade.sh could not prepare {root}", file=details)
        else:
            with redirect_stdout(details):
                status, passed = run_step(step, root, config, args.verbose)
            label, color = STEP_LABELS[status]
        points = int(status == STEP_PASSED and passed == total)
        score += points
        passed_checks += passed
        total_checks += total
        overall = max(overall, status)
        count = f"{passed}/{total}"
        print(f"\n  {step}  {topic}  │  {count} checks  │  {points}%  │  {status_label(label, color)}")
        for line in details.getvalue().splitlines():
            print(f"  │ {line.removeprefix('  ')}")
        rows.append(((step, topic, count, f"{points}%"), label, color))

    print(f"\n  {status_label('03  SCORE SUMMARY', CYAN)}")
    totals = ("Total", "", f"{passed_checks}/{total_checks}", f"{score}%")
    print_score_table(rows, totals)
    print(f"\n  Checksum  {args.grader_checksum}  {status_label(PASS, GREEN)}")
    return overall


if __name__ == "__main__":
    raise SystemExit(main())
