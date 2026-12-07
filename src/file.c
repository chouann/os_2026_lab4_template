#include <linux/fs.h>
#include <linux/uaccess.h>
#include "osfs.h"

/*
 * Function: osfs_read
 * Description: Reads data from a file.
 * Inputs:
 *   - filp: The file pointer representing the file to read from.
 *   - buf: The user-space buffer to copy the data into.
 *   - len: The number of bytes to read.
 *   - ppos: The file position pointer.
 * Returns:
 *   - The number of bytes read on success.
 *   - 0 if the end of the file is reached.
 *   - -EINVAL if the read position is negative and the file has a data block.
 *   - -EFAULT if no bytes could be copied to user space.
 */
static ssize_t osfs_read(struct file *filp, char __user *buf, size_t len, loff_t *ppos)
{
    struct inode *inode = file_inode(filp);
    struct osfs_inode *osfs_inode = inode->i_private;
    struct osfs_sb_info *sb_info = inode->i_sb->s_fs_info;
    const char *data_block;
    loff_t pos;
    size_t remaining;
    ssize_t bytes_read;

    inode_lock(inode);

    /* STEP 1: Check the position and limit the read to the bytes in the file. */
    if (!osfs_inode->i_blocks) {
        inode_unlock(inode);
        return 0;
    }
    pos = *ppos;
    if (pos < 0) {
        inode_unlock(inode);
        return -EINVAL;
    }
    if (!len || pos >= osfs_inode->i_size) {
        inode_unlock(inode);
        return 0;
    }
    len = min_t(size_t, len, osfs_inode->i_size - pos);

    /* STEP 2: Copy to user space and count the bytes actually transferred. */
    data_block = sb_info->data_blocks + osfs_inode->i_block * OSFS_BLOCK_SIZE;
    remaining = copy_to_user(buf, data_block + pos, len);
    if (remaining == len) {
        inode_unlock(inode);
        return -EFAULT;
    }
    bytes_read = len - remaining;

    /* STEP 3: Advance the position and record the access time. */
    *ppos = pos + bytes_read;
    osfs_inode->__i_atime = current_time(inode);
    inode_set_atime_to_ts(inode, osfs_inode->__i_atime);

    inode_unlock(inode);
    return bytes_read;
}


/*
 * Function: osfs_write
 * Description: Writes data to a file.
 * Inputs:
 *   - filp: The file pointer representing the file to write to.
 *   - buf: The user-space buffer containing the data to write.
 *   - len: The number of bytes to write.
 *   - ppos: The file position pointer.
 * Returns:
 *   - The number of bytes written on success.
 *   - A short write if only some bytes fit or can be copied.
 *   - -EFAULT if no bytes can be copied from user space.
 *   - -EFBIG if a nonempty write starts at or past the block boundary.
 *   - -ENOSPC if a data block is required but unavailable.
 *   - -EINVAL if the write position is negative.
 */
static ssize_t osfs_write(struct file *filp, const char __user *buf, size_t len, loff_t *ppos)
{
    /* STEP 1: Get the VFS inode, the private inode, and the allocation state. */
    struct inode *inode = file_inode(filp);
    struct osfs_inode *osfs_inode = inode->i_private;
    struct osfs_sb_info *sb_info = inode->i_sb->s_fs_info;
    char *data_block;
    uint32_t block_no;
    loff_t pos;
    ssize_t bytes_written;

    /* TODO [2-1] STEP 2: Return 0 for an empty write. Under the inode lock, use EOF for
     * append or the supplied position otherwise. Reject negative positions
     * and writes starting outside the block, then clip the length to fit.
     */

    /* TODO [2-1] STEP 3: Check if a data block has been allocated; if not, allocate one */

    /* TODO [2-1] STEP 4: Copy into the block at the write position. Subtract the
     * uncopied bytes from the requested length to get bytes_written.
     * If nothing was copied, release any newly reserved block and fail.
     */

    /* TODO [2-2] STEP 5: Update the VFS inode and the private inode.
     * Record the new block number in the private inode and update both block counts.
     * Advance ppos by bytes_written and update the file size if it grew.
     * Update the timestamps in both inodes.
     */

    /* TODO [2-2] STEP 6: Release the inode lock and return the actual bytes written. */
    
}

/*
 * Function: osfs_setattr
 * Description: Applies attribute changes to the VFS inode and the private inode.
 * Inputs:
 *   - idmap: The mount ID map.
 *   - dentry: The entry whose inode attributes are changing.
 *   - attr: The requested values and flags indicating which fields to change.
 * Returns:
 *   - 0 on success.
 *   - A negative error if validation or a permission check fails.
 *   - -EINVAL if a size change targets an inode other than a regular file.
 *   - -EFBIG if the requested size exceeds one data block.
 *   - -ENOSPC if growing the file requires a block and none is available.
 */
int osfs_setattr(struct mnt_idmap *idmap, struct dentry *dentry, struct iattr *attr)
{
    struct inode *inode = d_inode(dentry);
    struct osfs_inode *osfs_inode = inode->i_private;
    struct osfs_sb_info *sb_info = inode->i_sb->s_fs_info;
    char *data_block;
    int ret;

    /* The VFS holds the inode lock; validate the request before changing it. */
    ret = setattr_prepare(idmap, dentry, attr);
    if (ret)
        return ret;

    /* Resize only when the request includes a new file size. */
    if (attr->ia_valid & ATTR_SIZE) {
        loff_t size = attr->ia_size;

        if (!S_ISREG(inode->i_mode))
            return -EINVAL;
        if (size > OSFS_BLOCK_SIZE)
            return -EFBIG;

        /* Release the block at size zero, or clear the range changed by resizing. */
        if (!size && osfs_inode->i_blocks) {
            osfs_free_data_block(sb_info, osfs_inode->i_block);
            osfs_inode->i_block = 0;
            osfs_inode->i_blocks = 0;
            inode->i_blocks = 0;
        } 
        else if (size < osfs_inode->i_size && osfs_inode->i_blocks) {
            data_block = sb_info->data_blocks + osfs_inode->i_block * OSFS_BLOCK_SIZE;
            memset(data_block + size, 0, osfs_inode->i_size - size);
        } 
        else if (size > osfs_inode->i_size) {
            if (!osfs_inode->i_blocks) {
                ret = osfs_alloc_data_block(sb_info, &osfs_inode->i_block);
                if (ret)
                    return ret;
                osfs_inode->i_blocks = 1;
                inode->i_blocks = OSFS_SECTORS_PER_BLOCK;
            }
            data_block = sb_info->data_blocks + osfs_inode->i_block * OSFS_BLOCK_SIZE;
            memset(data_block + osfs_inode->i_size, 0, size - osfs_inode->i_size);
        }
        osfs_inode->i_size = size;
        i_size_write(inode, size);
    }

    /* Apply metadata changes to the VFS inode, then mirror them in osfs. */
    setattr_copy(idmap, inode, attr);
    osfs_inode->i_mode = inode->i_mode;
    osfs_inode->i_uid = i_uid_read(inode);
    osfs_inode->i_gid = i_gid_read(inode);
    osfs_inode->__i_atime = inode_get_atime(inode);
    osfs_inode->__i_mtime = inode_get_mtime(inode);
    osfs_inode->__i_ctime = inode_get_ctime(inode);
    return 0;
}

/**
 * Struct: osfs_file_inode_operations
 * Description: Defines the inode operations for regular files in osfs.
 * Note: Add additional operations such as getattr as needed.
 */
const struct inode_operations osfs_file_inode_operations = {
    .setattr = osfs_setattr,
    /* Add inode operations here, e.g., .getattr = osfs_getattr, */
};

/**
 * Struct: osfs_file_operations
 * Description: Defines the file operations for regular files in osfs.
 */
const struct file_operations osfs_file_operations = {
    .open = generic_file_open, // Use generic open or implement osfs_open if needed
    .read = osfs_read,
    .write = osfs_write,
    .llseek = default_llseek,
    /* Add other operations as needed */
};


