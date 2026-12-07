#include <linux/fs.h>
#include <linux/uaccess.h>
#include "osfs.h"

/*
 * Function: osfs_get_osfs_inode
 * Description: Locates a slot in the osfs inode table by inode number.
 *   The inode bitmap tracks whether the slot is allocated.
 * Inputs:
 *   - sb: The superblock of the filesystem.
 *   - ino: The inode number to retrieve.
 * Returns:
 *   - A pointer to the slot for a valid inode number.
 *   - NULL for the reserved inode number 0 or an out-of-bounds number.
 */
struct osfs_inode *osfs_get_osfs_inode(struct super_block *sb, uint32_t ino)
{
    struct osfs_sb_info *sb_info = sb->s_fs_info;

    if (ino == 0 || ino >= sb_info->inode_count)
        return NULL;
    return &((struct osfs_inode *)(sb_info->inode_table))[ino];
}

/*
 * Function: osfs_get_free_inode
 * Description: Reserves a free inode number and updates the free count
 *   under alloc_lock. The caller initializes the inode table slot.
 * Inputs:
 *   - sb_info: The superblock information of the filesystem.
 * Returns:
 *   - The allocated inode number on success.
 *   - -ENOSPC if no free inode is available.
 */
int osfs_get_free_inode(struct osfs_sb_info *sb_info)
{
    unsigned long ino;

    mutex_lock(&sb_info->alloc_lock);
    ino = find_next_zero_bit(sb_info->inode_bitmap, sb_info->inode_count, ROOT_INODE + 1);
    if (ino >= sb_info->inode_count) {
        mutex_unlock(&sb_info->alloc_lock);
        pr_err("osfs_get_free_inode: No free osfs_inode available\n");
        return -ENOSPC;
    }
    set_bit(ino, sb_info->inode_bitmap);
    sb_info->nr_free_inodes--;
    mutex_unlock(&sb_info->alloc_lock);

    return (int)ino;
}

/*
 * Function: osfs_free_inode_slot
 * Description: Returns an allocated inode number to the bitmap and updates
 *   the free count under alloc_lock.
 * Inputs:
 *   - sb_info: The superblock information of the filesystem.
 *   - ino: The allocated inode number the caller no longer needs.
 */
void osfs_free_inode_slot(struct osfs_sb_info *sb_info, uint32_t ino)
{
    mutex_lock(&sb_info->alloc_lock);
    clear_bit(ino, sb_info->inode_bitmap);
    sb_info->nr_free_inodes++;
    mutex_unlock(&sb_info->alloc_lock);
}

/*
 * Function: osfs_iget
 * Description: Looks up a VFS inode by superblock and inode number. On a
 *   cache miss, initializes it from the osfs inode table.
 * Inputs:
 *   - sb: The superblock of the filesystem.
 *   - ino: The inode number to load.
 * Returns:
 *   - A referenced VFS inode on success.
 *   - ERR_PTR(-EFAULT) if there is no slot for the given inode number.
 *   - ERR_PTR(-ENOMEM) if memory allocation for the inode fails.
 */
struct inode *osfs_iget(struct super_block *sb, unsigned long ino)
{
    struct osfs_inode *osfs_inode;
    struct inode *inode;

    osfs_inode = osfs_get_osfs_inode(sb, ino);
    if (!osfs_inode)
        return ERR_PTR(-EFAULT);

    /* Reuse the cached inode or insert an I_NEW inode into the cache. */
    inode = iget_locked(sb, ino);
    if (!inode)
        return ERR_PTR(-ENOMEM);
    /* iget_locked() waits for another caller's initialization to finish. */
#if OSFS_AT_LEAST(6, 19, 0)
    if (!(inode_state_read_once(inode) & I_NEW))
#else
    if (!(READ_ONCE(inode->i_state) & I_NEW))
#endif
        return inode;

    inode->i_mode = osfs_inode->i_mode;
    i_uid_write(inode, osfs_inode->i_uid);
    i_gid_write(inode, osfs_inode->i_gid);
    inode_set_atime_to_ts(inode, osfs_inode->__i_atime);
    inode_set_mtime_to_ts(inode, osfs_inode->__i_mtime);
    inode_set_ctime_to_ts(inode, osfs_inode->__i_ctime);
    i_size_write(inode, osfs_inode->i_size);
    /* Convert the osfs block count to the VFS unit of 512 bytes. */
    inode->i_blocks = osfs_inode->i_blocks * OSFS_SECTORS_PER_BLOCK;
    set_nlink(inode, osfs_inode->i_links_count);
    inode->i_private = osfs_inode;

    if (S_ISDIR(inode->i_mode)) {
        inode->i_op = &osfs_dir_inode_operations;
        inode->i_fop = &osfs_dir_operations;
    } else if (S_ISREG(inode->i_mode)) {
        inode->i_op = &osfs_file_inode_operations;
        inode->i_fop = &osfs_file_operations;
    }

    /* Clear I_NEW and wake lookups waiting for this inode. */
    unlock_new_inode(inode);

    return inode;
}

/*
 * Function: osfs_alloc_data_block
 * Description: Reserves a free data block and updates the free count under
 *   alloc_lock. Clears the block before returning it to the caller.
 * Inputs:
 *   - sb_info: The superblock information of the filesystem.
 *   - block_no: Pointer to store the allocated block number.
 * Returns:
 *   - 0 on successful allocation.
 *   - -ENOSPC if no free data block is available.
 */
int osfs_alloc_data_block(struct osfs_sb_info *sb_info, uint32_t *block_no)
{
    unsigned long block;

    mutex_lock(&sb_info->alloc_lock);
    block = find_first_zero_bit(sb_info->block_bitmap, sb_info->block_count);
    if (block >= sb_info->block_count) {
        mutex_unlock(&sb_info->alloc_lock);
        pr_err("osfs_alloc_data_block: No free data block available\n");
        return -ENOSPC;
    }
    set_bit(block, sb_info->block_bitmap);
    sb_info->nr_free_blocks--;
    mutex_unlock(&sb_info->alloc_lock);

    /* The bitmap reservation keeps other allocations away during zeroing. */
    memset(sb_info->data_blocks + block * OSFS_BLOCK_SIZE, 0, OSFS_BLOCK_SIZE);
    *block_no = block;
    return 0;
}

/*
 * Function: osfs_free_data_block
 * Description: Returns an allocated block to the bitmap and updates the free
 *   count under alloc_lock. The next allocation clears the old contents.
 * Inputs:
 *   - sb_info: The superblock information of the filesystem.
 *   - block_no: The allocated block number the caller no longer needs.
 */
void osfs_free_data_block(struct osfs_sb_info *sb_info, uint32_t block_no)
{
    mutex_lock(&sb_info->alloc_lock);
    clear_bit(block_no, sb_info->block_bitmap);
    sb_info->nr_free_blocks++;
    mutex_unlock(&sb_info->alloc_lock);
}
