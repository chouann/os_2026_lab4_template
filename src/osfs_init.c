#include <linux/fs_context.h>
#include <linux/init.h>
#include <linux/module.h>
#include "osfs.h"

/* Keep the version-specific mount callbacks separate from initialization. */
#if OSFS_AT_LEAST(6, 18, 0)
static int osfs_get_tree(struct fs_context *fc)
{
    return get_tree_nodev(fc, osfs_fill_super);
}

static const struct fs_context_operations osfs_context_ops = {
    .get_tree = osfs_get_tree,
};

static int osfs_init_fs_context(struct fs_context *fc)
{
    fc->ops = &osfs_context_ops;
    return 0;
}
#else
/*
 * Function: osfs_mount
 * Description: Handles the mounting of the osfs filesystem.
 * Inputs:
 *   - fs_type: The file system type structure.
 *   - flags: Mount flags.
 *   - dev_name: Device name (not used in nodev filesystem).
 *   - data: Data passed during mount.
 * Returns:
 *   - A dentry pointer to the root of the mounted filesystem.
 */
static struct dentry *osfs_mount(struct file_system_type *fs_type, int flags, const char *dev_name, void *data)
{
    return mount_nodev(fs_type, flags, data, osfs_fill_super);
}
#endif

/*
 * Function: osfs_kill_superblock
 * Description: Cleans up and releases the superblock of the filesystem.
 * Inputs:
 *   - sb: The superblock to be killed.
 * Returns:
 *   - None.
 */
static void osfs_kill_superblock(struct super_block *sb)
{
    struct osfs_sb_info *sb_info = sb->s_fs_info;

    /* Keep the inode table and data blocks alive during VFS teardown. */
    kill_anon_super(sb);
    sb->s_fs_info = NULL;
    vfree(sb_info);
    pr_debug("osfs: superblock teardown complete\n");
}
/*
 * Struct: osfs_type
 * Description: Defines the file system type for osfs.
 */
struct file_system_type osfs_type = {
    .owner = THIS_MODULE,
    .name = "osfs",
#if OSFS_AT_LEAST(6, 18, 0)
    .init_fs_context = osfs_init_fs_context,
#else
    .mount = osfs_mount,
#endif
    .kill_sb = osfs_kill_superblock,
    .fs_flags = FS_USERNS_MOUNT,
};

/*
 * Function: osfs_init
 * Description: Initializes the osfs module by registering the filesystem.
 * Inputs:
 *   - None.
 * Returns:
 *   - 0 on successful registration.
 *   - A negative error code on failure.
 */
static int __init osfs_init(void)
{
    int ret;

    ret = register_filesystem(&osfs_type);
    if (ret) {
        pr_err("osfs_init: Failed to register file system\n");
        return ret;
    }

    pr_info("osfs: Successfully registered file system. Module loaded.\n");
    return 0;
}

/*
 * Function: osfs_exit
 * Description: Cleans up the osfs module by unregistering the filesystem.
 * Inputs:
 *   - None.
 * Returns:
 *   - None.
 */
static void __exit osfs_exit(void)
{
    int ret;

    ret = unregister_filesystem(&osfs_type);
    if (ret)
        pr_err("osfs_exit: Failed to unregister file system\n");
    else
        pr_info("osfs: Successfully unregistered. Module unloaded.\n");
}

module_init(osfs_init);
module_exit(osfs_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("OSLAB");
MODULE_DESCRIPTION("A simple memory-based file system kernel module");
