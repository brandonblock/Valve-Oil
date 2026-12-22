//! NFS v3 and v4 through libnfs.

use std::ffi::{c_char, c_int, c_void, CStr, CString};

use crate::{fault, join, Entry, Fault, Listing, Share, Target};

/// `struct nfsdirent`.
#[repr(C)]
struct Dirent {
    next: *mut Dirent,
    name: *mut c_char,
    inode: u64,
    kind: u32,
    mode: u32,
    size: u64,
    accessed: libc::timeval,
    modified: libc::timeval,
    changed: libc::timeval,
    uid: u32,
    gid: u32,
    links: u32,
    dev: u64,
    rdev: u64,
    block_size: u64,
    blocks: u64,
    used: u64,
    accessed_ns: u32,
    modified_ns: u32,
    changed_ns: u32,
}

/// `struct nfs_stat_64`: 17 numbers, of which these are the size's and the date's places.
type Stat = [u64; 17];
const STAT_SIZE: usize = 7;
const STAT_MODIFIED: usize = 11;

const TYPE_FILE: u32 = 1;
const TYPE_FOLDER: u32 = 2;
/// The library's own limit for an answer. The process's is what holds.
const ANSWER_MILLISECONDS: c_int = 30_000;
/// Version 3 needs three services to answer, and a firewall may swallow the first, so it gets half of the time to sign
/// in and leaves version 4 the rest.
const VERSION_3_MILLISECONDS: c_int = 4_000;

extern "C" {
    fn nfs_init_context() -> *mut c_void;
    fn nfs_destroy_context(nfs: *mut c_void);
    fn nfs_set_version(nfs: *mut c_void, version: c_int) -> c_int;
    fn nfs_set_timeout(nfs: *mut c_void, milliseconds: c_int);
    fn nfs_set_autoreconnect(nfs: *mut c_void, retries: c_int);
    fn nfs_set_readonly(nfs: *mut c_void, readonly: c_int);
    fn nfs_set_dircache(nfs: *mut c_void, enabled: c_int);
    fn nfs_set_nfsport(nfs: *mut c_void, port: c_int);
    fn nfs_mount(nfs: *mut c_void, server: *const c_char, export: *const c_char) -> c_int;
    fn nfs_umount(nfs: *mut c_void) -> c_int;
    fn nfs_get_error(nfs: *mut c_void) -> *mut c_char;
    fn nfs_opendir(nfs: *mut c_void, path: *const c_char, dir: *mut *mut c_void) -> c_int;
    fn nfs_readdir(nfs: *mut c_void, dir: *mut c_void) -> *const Dirent;
    fn nfs_closedir(nfs: *mut c_void, dir: *mut c_void);
    fn nfs_open(nfs: *mut c_void, path: *const c_char, flags: c_int, file: *mut *mut c_void) -> c_int;
    fn nfs_close(nfs: *mut c_void, file: *mut c_void) -> c_int;
    fn nfs_fstat64(nfs: *mut c_void, file: *mut c_void, stat: *mut Stat) -> c_int;
    fn nfs_read(nfs: *mut c_void, file: *mut c_void, buffer: *mut c_void, count: usize) -> c_int;
}

pub struct Nfs {
    context: *mut c_void,
    file: *mut c_void,
    version: u8,
}

fn c_string(text: &str) -> Result<CString, Fault> {
    CString::new(text).map_err(|_| Fault::Other("a name holds a zero byte".into()))
}

impl Nfs {
    pub fn open(target: &Target, version: u8) -> Result<Nfs, Fault> {
        let server = c_string(&target.host)?;
        let export = c_string(&format!("/{}", target.folder.trim_matches('/')))?;
        // SAFETY: the context is checked, and the library copies each string during the call it's given to.
        unsafe {
            let context = nfs_init_context();
            if context.is_null() {
                return Err(Fault::Other("no memory for a connection".into()));
            }
            let nfs = Nfs {
                context,
                file: std::ptr::null_mut(),
                version,
            };
            if nfs_set_version(context, version.into()) != 0 {
                return Err(nfs.fault(0));
            }
            nfs_set_timeout(
                context,
                if version == 3 {
                    VERSION_3_MILLISECONDS
                } else {
                    ANSWER_MILLISECONDS
                },
            );
            // A lost connection ends the use of the share rather than being made again without end, which is the
            // library's default.
            nfs_set_autoreconnect(context, 0);
            nfs_set_readonly(context, 1);
            nfs_set_dircache(context, 0);
            if let Some(port) = target.port {
                nfs_set_nfsport(context, port.into());
            }
            let result = nfs_mount(context, server.as_ptr(), export.as_ptr());
            if result != 0 {
                return Err(nfs.fault(result));
            }
            nfs_set_timeout(context, ANSWER_MILLISECONDS);
            Ok(nfs)
        }
    }

    fn fault(&self, errno: i32) -> Fault {
        // SAFETY: the library keeps the text until the next call on the context, and gives null for none.
        let text = unsafe {
            let text = nfs_get_error(self.context);
            match text.is_null() {
                true => String::new(),
                false => CStr::from_ptr(text).to_string_lossy().into_owned(),
            }
        };
        fault(errno, text)
    }

    fn close_file(&mut self) {
        if !self.file.is_null() {
            // SAFETY: the file is open on this context and forgotten here.
            unsafe { nfs_close(self.context, self.file) };
            self.file = std::ptr::null_mut();
        }
    }
}

impl Share for Nfs {
    fn list(&mut self, folder: &str) -> Result<Listing, Fault> {
        let path = c_string(&format!("/{}", join("", folder)))?;
        let mut listing = Listing::default();
        // SAFETY: the folder is only read when it was opened, and closed after its last entry is copied.
        unsafe {
            let mut dir = std::ptr::null_mut();
            let result = nfs_opendir(self.context, path.as_ptr(), &mut dir);
            if result != 0 {
                return Err(self.fault(result));
            }
            while let Some(entry) = nfs_readdir(self.context, dir).as_ref() {
                if !matches!(entry.kind, TYPE_FILE | TYPE_FOLDER) {
                    continue;
                }
                let Ok(name) = CStr::from_ptr(entry.name).to_str() else {
                    continue;
                };
                let added = listing.add(Entry {
                    name: name.to_string(),
                    folder: entry.kind == TYPE_FOLDER,
                    size: entry.size,
                    modified: Some(entry.modified.tv_sec),
                });
                if !added {
                    break;
                }
            }
            nfs_closedir(self.context, dir);
        }
        Ok(listing)
    }

    fn open(&mut self, file: &str) -> Result<(u64, Option<i64>), Fault> {
        self.close_file();
        let path = c_string(&format!("/{}", join("", file)))?;
        // SAFETY: the file is only used when it was opened, and the zeroed struct is the library's.
        unsafe {
            let result = nfs_open(self.context, path.as_ptr(), libc::O_RDONLY, &mut self.file);
            if result != 0 {
                self.file = std::ptr::null_mut();
                return Err(self.fault(result));
            }
            let mut stat: Stat = [0; 17];
            let result = nfs_fstat64(self.context, self.file, &mut stat);
            if result != 0 {
                return Err(self.fault(result));
            }
            Ok((stat[STAT_SIZE], Some(stat[STAT_MODIFIED] as i64)))
        }
    }

    fn read(&mut self, buffer: &mut [u8]) -> Result<usize, Fault> {
        // SAFETY: the library writes at most the buffer's length into it.
        let got = unsafe { nfs_read(self.context, self.file, buffer.as_mut_ptr().cast(), buffer.len()) };
        if got < 0 {
            return Err(self.fault(got));
        }
        Ok(got as usize)
    }

    fn close(mut self: Box<Self>) {
        self.close_file();
        // SAFETY: the context is mounted. Dropping it frees it.
        unsafe { nfs_umount(self.context) };
    }

    fn version(&self) -> Option<u8> {
        Some(self.version)
    }
}

impl Drop for Nfs {
    fn drop(&mut self) {
        // SAFETY: the context is freed once, here.
        unsafe { nfs_destroy_context(self.context) };
    }
}
