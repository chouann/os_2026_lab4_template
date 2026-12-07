#include <linux/fs.h>
#include <linux/string.h>
#include <linux/slab.h>
#include "osfs.h"

/*
 * Function: osfs_lookup
 * Description: Looks up a name in the parent directory.
 * Inputs:
 *   - dir: The inode of the directory to search in.
 *   - dentry: The dentry representing the file to look up.
 *   - flags: Flags for the lookup operation.
 * Returns:
 *   - NULL if the supplied dentry was filled or the name was marked absent.
 *   - An existing dentry if one is reused.
 *   - An error pointer if lookup fails.
 */
static struct dentry *osfs_lookup(struct inode *dir, struct dentry *dentry, unsigned int flags)
{
    struct osfs_sb_info *sb_info = dir->i_sb->s_fs_info;
    struct osfs_inode *parent_inode = dir->i_private;
    void *dir_data_block;
    struct osfs_dir_entry *dir_entries;
    int dir_entry_count;
    int i;
    struct inode *inode = NULL;

    // pr_info("osfs_lookup: Looking up '%.*s' in inode %lu\n",
            // (int)dentry->d_name.len, dentry->d_name.name, dir->i_ino);

    /* Read the parent directory's data block */
    dir_data_block = sb_info->data_blocks + parent_inode->i_block * OSFS_BLOCK_SIZE;

    /* Calculate the number of directory entries */
    dir_entry_count = parent_inode->i_size / sizeof(struct osfs_dir_entry);
    dir_entries = (struct osfs_dir_entry *)dir_data_block;

    /* Traverse the directory entries to find a matching filename */
    for (i = 0; i < dir_entry_count; i++) {
        if (strlen(dir_entries[i].filename) == dentry->d_name.len &&
            strncmp(dir_entries[i].filename, dentry->d_name.name, dentry->d_name.len) == 0) {
            /* File found, get inode */
            inode = osfs_iget(dir->i_sb, dir_entries[i].inode_no);
            if (IS_ERR(inode)) {
                pr_err("osfs_lookup: Fail to get inode %u\n", dir_entries[i].inode_no);
                return ERR_CAST(inode);
            }
            return d_splice_alias(inode, dentry);
        }
    }

    d_add(dentry, NULL);
    return NULL;
}

/*
 * Function: osfs_iterate
 * Description: Iterates over the entries in a directory.
 * Inputs:
 *   - filp: The file pointer representing the directory.
 *   - ctx: The directory context used for iteration.
 * Returns:
 *   - 0 when the list ends or the next entry will not fit in this read.
 *     A later read can resume at the first entry that did not fit.
 */
static int osfs_iterate(struct file *filp, struct dir_context *ctx)
{
    struct inode *inode = file_inode(filp);
    struct osfs_sb_info *sb_info = inode->i_sb->s_fs_info;
    struct osfs_inode *osfs_inode = inode->i_private;
    void *dir_data_block;
    struct osfs_dir_entry *dir_entries;
    int dir_entry_count;
    int i;

    if (!dir_emit_dots(filp, ctx))
        return 0;

    dir_data_block = sb_info->data_blocks + osfs_inode->i_block * OSFS_BLOCK_SIZE;
    dir_entry_count = osfs_inode->i_size / sizeof(struct osfs_dir_entry);
    dir_entries = (struct osfs_dir_entry *)dir_data_block;

    /* Adjust the index based on ctx->pos */
    if (ctx->pos - 2 >= dir_entry_count)
        return 0;
    i = ctx->pos - 2;

    for (; i < dir_entry_count; i++) {
        struct osfs_dir_entry *entry = &dir_entries[i];
        unsigned int type = DT_UNKNOWN;

        /* Advance the directory cursor only after the entry is emitted. */
        if (!dir_emit(ctx, entry->filename, strlen(entry->filename), entry->inode_no, type))
            return 0;

        ctx->pos++;
    }

    return 0;
}

/*
 * Function: osfs_new_inode
 * Description: Allocates and initializes an inode for a new file or directory.
 * Inputs:
 *   - idmap: The mount ID map.
 *   - dir: The inode of the directory where the new inode will be created.
 *   - mode: The mode (permissions and type) for the new inode.
 * Returns:
 *   - A pointer to the newly created inode on success.
 *   - An error pointer on failure:
 *      - ERR_PTR(-EINVAL) for an unsupported file type
 *      - ERR_PTR(-ENOSPC) for exhausted inode or block
 *      - ERR_PTR(-ENOMEM) for memory allocation failure
 *      - ERRPTR(-EIO) if the slot is missing.
 */
static struct inode *osfs_new_inode(struct mnt_idmap *idmap, const struct inode *dir, umode_t mode)
{
    struct super_block *sb = dir->i_sb;
    struct osfs_sb_info *sb_info = sb->s_fs_info;
    struct inode *inode;
    struct osfs_inode *osfs_inode;
    uint32_t block_no = 0;
    int ino, ret;

    /* Check if the mode is supported. */
    if (!S_ISDIR(mode) && !S_ISREG(mode)) {
        pr_err("osfs_new_inode: File type not supported (only directory and regular file supported)\n");
        return ERR_PTR(-EINVAL);
    }

    /* Allocate a new inode number. */
    ino = osfs_get_free_inode(sb_info);
    if (ino < 0)
        return ERR_PTR(ino);

    /* Check the reserved slot before allocating a block or VFS inode. */
    osfs_inode = osfs_get_osfs_inode(sb, ino);
    if (!osfs_inode) {
        pr_err("osfs_new_inode: Failed to get osfs_inode for inode %d\n", ino);
        ret = -EIO;
        goto free_inode_slot;
    }

    /* Directories need a block now. Regular files allocate on first write. */
    if (S_ISDIR(mode)) {
        ret = osfs_alloc_data_block(sb_info, &block_no);
        if (ret)
            goto free_inode_slot;
    }

    /* Allocate a new VFS inode and reserve its identity in the inode cache. */
    inode = iget_locked(sb, ino);
    if (!inode) {
        ret = -ENOMEM;
        goto free_block;
    }

    /* Initialize inode owner and permissions. */
    inode_init_owner(idmap, inode, dir, mode);
    simple_inode_init_ts(inode);

    /* Set inode operations based on file type. */
    if (S_ISDIR(mode)) {
        inode->i_op = &osfs_dir_inode_operations;
        inode->i_fop = &osfs_dir_operations;
        set_nlink(inode, 2); // Its own "." and its name in the parent.
        inode->i_blocks = OSFS_SECTORS_PER_BLOCK;
    } else { // S_ISREG(mode)
        inode->i_op = &osfs_file_inode_operations;
        inode->i_fop = &osfs_file_operations;
        set_nlink(inode, 1); // Its name in the parent directory.
    }

    memset(osfs_inode, 0, sizeof(*osfs_inode));
    /* Initialize osfs_inode */
    osfs_inode->i_ino = ino;
    osfs_inode->i_mode = inode->i_mode;
    osfs_inode->i_uid = i_uid_read(inode);
    osfs_inode->i_gid = i_gid_read(inode);
    osfs_inode->i_links_count = inode->i_nlink;
    osfs_inode->i_block = block_no;
    osfs_inode->i_blocks = S_ISDIR(mode) ? 1 : 0;
    osfs_inode->__i_atime = inode_get_atime(inode);
    osfs_inode->__i_mtime = inode_get_mtime(inode);
    osfs_inode->__i_ctime = inode_get_ctime(inode);
    inode->i_private = osfs_inode;

    unlock_new_inode(inode);
    return inode;

free_block:
    if (S_ISDIR(mode))
        osfs_free_data_block(sb_info, block_no);
free_inode_slot:
    osfs_free_inode_slot(sb_info, ino);
    return ERR_PTR(ret);
}

/*
 * Function: osfs_add_dir_entry
 * Description: Adds a name and inode number to the parent directory.
 * Inputs:
 *   - dir: The inode of the parent directory.
 *   - inode_no: The inode number associated with the name.
 *   - name: The name to store.
 *   - name_len: The length of the name in bytes.
 * Returns:
 *   - 0 on success.
 *   - -ENOSPC if the directory is full.
 *   - -EEXIST if the name is already present.
 */
static int osfs_add_dir_entry(struct inode *dir, uint32_t inode_no, const char *name, size_t name_len)
{
    struct osfs_sb_info *sb_info = dir->i_sb->s_fs_info;
    struct osfs_inode *parent_inode = dir->i_private;
    void *dir_data_block;
    struct osfs_dir_entry *dir_entries;
    int dir_entry_count;
    int i;

    /* Read the parent directory's data block */
    dir_data_block = sb_info->data_blocks + parent_inode->i_block * OSFS_BLOCK_SIZE;

    /* Calculate the existing number of directory entries */
    dir_entry_count = parent_inode->i_size / sizeof(struct osfs_dir_entry);
    if (dir_entry_count >= MAX_DIR_ENTRIES) {
        pr_err("osfs_add_dir_entry: Parent directory is full\n");
        return -ENOSPC;
    }

    dir_entries = (struct osfs_dir_entry *)dir_data_block;

    /* Check if a file with the same name exists */
    for (i = 0; i < dir_entry_count; i++) {
        if (strlen(dir_entries[i].filename) == name_len &&
            strncmp(dir_entries[i].filename, name, name_len) == 0) {
            pr_warn("osfs_add_dir_entry: File '%.*s' already exists\n", (int)name_len, name);
            return -EEXIST;
        }
    }

    /* Add a new directory entry */
    memcpy(dir_entries[dir_entry_count].filename, name, name_len);
    dir_entries[dir_entry_count].filename[name_len] = '\0';
    dir_entries[dir_entry_count].inode_no = inode_no;

    /* Update the size of the parent directory */
    parent_inode->i_size += sizeof(struct osfs_dir_entry);

    return 0;
}


/*
 * Function: osfs_create
 * Description: Creates an empty file or directory in the parent directory.
 * Inputs:
 *   - idmap: The mount ID map.
 *   - dir: The inode of the parent directory.
 *   - dentry: The dentry for the new entry.
 *   - mode: The permissions and type of the new entry.
 *   - excl: Whether the creation should be exclusive.
 * Returns:
 *   - 0 on success.
 *   - -ENAMETOOLONG if the name is too long.
 *   - A negative error from allocating the inode or adding the directory entry.
 */
static int osfs_create(struct mnt_idmap *idmap, struct inode *dir, struct dentry *dentry, umode_t mode, bool excl)
{
    /* STEP 1: Parse the parent directory passed by the VFS */
    struct osfs_inode *parent_inode = dir->i_private;
    struct inode *inode;
    int ret;

    /* TODO [1-1] STEP 2: Validate the file name length */
    
    /* TODO [1-1] STEP 3: Allocate and initialize VFS & osfs inode */

    /* TODO [1-1] STEP 4: Parent directory entry update for the new file */

    /* TODO [1-2] STEP 5: Update the parent directory's metadata */

    /* TODO [1-2] STEP 6: Bind the inode to the VFS dentry */
    
    /* Can uncomment it after getting valid inode */
    // pr_info("osfs_create: Entry '%.*s' created with inode %lu\n",
            // (int)dentry->d_name.len, dentry->d_name.name, inode->i_ino);
    return 0;
}

/*
 * Function: osfs_unlink
 * Description: Removes a file or an already-checked empty directory.
 * Inputs:
 *   - dir: The inode of the parent directory.
 *   - dentry: The dentry of the entry to remove.
 * Returns:
 *   - 0 on success.
 *   - -ENOENT if the directory entry is missing.
 */
static int osfs_unlink(struct inode *dir, struct dentry *dentry)
{
    struct osfs_sb_info *sb_info = dir->i_sb->s_fs_info;
    struct osfs_inode *parent = dir->i_private;
    struct inode *inode = d_inode(dentry);
    struct osfs_inode *entry_inode = inode->i_private;
    struct osfs_dir_entry *entries;
    unsigned int count = parent->i_size / sizeof(*entries);
    unsigned int i;
    struct timespec64 now;

    /* TODO [3-1] STEP 1: Find the entry by name and inode number. */

    /* TODO [3-1] STEP 2: Remove the entry and update the parent size. */

    /* TODO [3-2] STEP 3: Update link counts according to the entry type. */

    /* TODO [3-2] STEP 4: Update the parent and removed inode timestamps. */
    
    return 0;
}

/*
 * Function: osfs_rmdir
 * Description: Removes an empty subdirectory from its parent.
 * Inputs:
 *   - dir: The inode of the parent directory.
 *   - dentry: The dentry of the directory to remove.
 * Returns:
 *   - 0 on success.
 *   - -ENOTEMPTY if the directory contains entries.
 *   - -ENOENT if the directory entry is missing from the parent.
 */
static int osfs_rmdir(struct inode *dir, struct dentry *dentry)
{
    struct osfs_inode *child = d_inode(dentry)->i_private;

    /* The private size counts stored entries and excludes "." and "..". */
    if (child->i_size)
        return -ENOTEMPTY;

    return osfs_unlink(dir, dentry);
}

/*
 * Function: osfs_mkdir
 * Description: Creates an empty subdirectory in the parent directory.
 * Inputs:
 *   - idmap: The mount ID map.
 *   - dir: The inode of the parent directory.
 *   - dentry: The dentry representing the new directory.
 *   - mode: The mode (permissions) for the new directory.
 * Returns:
 *   - On Linux 6.15 or later, NULL on success or an error pointer on failure.
 *   - On older kernels, 0 on success or a negative error code on failure.
 */
#if OSFS_AT_LEAST(6, 15, 0)
static struct dentry *osfs_mkdir(struct mnt_idmap *idmap, struct inode *dir, struct dentry *dentry, umode_t mode)
{
    int ret;
    /* TODO [4-1] : Call osfs_create with the correct mode indicating a directory */
    
    return ret ? ERR_PTR(ret) : NULL;
}
#else
static int osfs_mkdir(struct mnt_idmap *idmap, struct inode *dir, struct dentry *dentry, umode_t mode)
{
    int ret;
    /* TODO [4-1] : Call osfs_create with the correct mode indicating a directory */
    
    return ret;
}
#endif

const struct inode_operations osfs_dir_inode_operations = {
    .lookup = osfs_lookup,
    .create = osfs_create,
    .unlink = osfs_unlink,
    .rmdir = osfs_rmdir,
    .setattr = osfs_setattr,
    .mkdir = osfs_mkdir,
    /* Add other operations as needed */
};

const struct file_operations osfs_dir_operations = {
    .iterate_shared = osfs_iterate,
    .llseek = generic_file_llseek,
    /* Add other operations as needed */
};
