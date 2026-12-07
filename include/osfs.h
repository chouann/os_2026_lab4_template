#ifndef _OSFS_H
#define _OSFS_H

#include <linux/types.h>
#include <linux/fs.h>
#include <linux/bitmap.h>
#include <linux/time.h>
#include <linux/slab.h>
#include <linux/vmalloc.h>
#include <linux/string.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/version.h>

/* Kernel version checks for VFS callbacks with different signatures. */
#define OSFS_AT_LEAST(major, minor, rev) \
    (LINUX_VERSION_CODE >= KERNEL_VERSION(major, minor, rev))
#define OSFS_LESS_EQUAL(major, minor, rev) \
    (LINUX_VERSION_CODE <= KERNEL_VERSION(major, minor, rev))

/*
 * Fixed grading configuration. Do not change these values in your grading.
 * If you modify, restore the original settings and rebuild before grading.
 */
#define OSFS_MAGIC 0x051AB520       // Filesystem identifier reported by statfs.
#define OSFS_BLOCK_SIZE 4096U      // Bytes per block and maximum regular file size.
#define OSFS_SECTORS_PER_BLOCK (OSFS_BLOCK_SIZE >> 9) // VFS uses 512-byte units.
#define INODE_COUNT 20             // Inode slots, including reserved slot 0.
#define DATA_BLOCK_COUNT 20        // Data blocks, including the root directory block.
#define MAX_FILENAME_LEN 255       // Name length in bytes, excluding the terminator.

/* Limits and sizes derived from the on-mount layout. */
#define MAX_DIR_ENTRIES (OSFS_BLOCK_SIZE / sizeof(struct osfs_dir_entry))

#define BITMAP_SIZE(bits) (((bits) + BITS_PER_LONG - 1) / BITS_PER_LONG)

/* Calculate the size of the bitmap (in units of unsigned long) */
#define INODE_BITMAP_SIZE BITMAP_SIZE(INODE_COUNT)
#define BLOCK_BITMAP_SIZE BITMAP_SIZE(DATA_BLOCK_COUNT)

#define ROOT_INODE 1 // Slot 0 is reserved. Ordinary allocation starts at 2.

/*
 * Struct: osfs_sb_info
 * Description: Tracks the layout and free space of one mounted osfs instance.
 */
struct osfs_sb_info {
    uint32_t magic;              // Magic number to identify the filesystem
    uint32_t block_size;         // Size of each data block
    uint32_t inode_count;        // Total number of inodes
    uint32_t block_count;        // Total number of data blocks
    uint32_t nr_free_inodes;     // Number of free inodes
    uint32_t nr_free_blocks;     // Number of free data blocks
    unsigned long *inode_bitmap; // Pointer to the inode bitmap
    unsigned long *block_bitmap; // Pointer to the data block bitmap
    void *inode_table;           // Pointer to the inode table
    void *data_blocks;           // Pointer to the data blocks area
    struct mutex alloc_lock;     // Protects both allocation bitmaps and free counts
};

/*
 * Struct: osfs_dir_entry
 * Description: Maps a stored filename to an inode number.
 */
struct osfs_dir_entry {
    char filename[MAX_FILENAME_LEN + 1]; // File name
    uint32_t inode_no;               // Corresponding inode number
};

/*
 * Struct: osfs_inode
 * Description: Stores file metadata and its data block number in the private table.
 */
struct osfs_inode {
    uint32_t i_ino;                     // Inode number
    uint32_t i_size;                    // File size in bytes
    uint32_t i_blocks;                  // Number of blocks occupied by the file
    uint16_t i_mode;                    // File mode (permissions and type)
    uint16_t i_links_count;             // Number of hard links
    uint32_t i_uid;                     // User ID of owner
    uint32_t i_gid;                     // Group ID of owner
    struct timespec64 __i_atime;        // Last access time
    struct timespec64 __i_mtime;        // Last modification time
    struct timespec64 __i_ctime;        // Last status change time
    uint32_t i_block;                   // Simplified handling, single data block pointer
};

/* Inode lookup and allocation helpers shared by the module sources. */
struct inode *osfs_iget(struct super_block *sb, unsigned long ino);
struct osfs_inode *osfs_get_osfs_inode(struct super_block *sb, uint32_t ino);
int osfs_get_free_inode(struct osfs_sb_info *sb_info);
int osfs_alloc_data_block(struct osfs_sb_info *sb_info, uint32_t *block_no);
void osfs_free_data_block(struct osfs_sb_info *sb_info, uint32_t block_no);
void osfs_free_inode_slot(struct osfs_sb_info *sb_info, uint32_t ino);
/* Superblock initialization and the shared attribute update callback. */
#if OSFS_AT_LEAST(6, 18, 0)
int osfs_fill_super(struct super_block *sb, struct fs_context *fc);
#else
int osfs_fill_super(struct super_block *sb, void *data, int silent);
#endif
int osfs_setattr(struct mnt_idmap *idmap, struct dentry *dentry, struct iattr *attr);
/* External Operations Structures */

/* Operation tables assigned to regular files and directories. */
extern const struct inode_operations osfs_file_inode_operations;
extern const struct file_operations osfs_file_operations;
extern const struct inode_operations osfs_dir_inode_operations;
extern const struct file_operations osfs_dir_operations;

#endif // _OSFS_H
