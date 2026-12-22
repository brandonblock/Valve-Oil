//! SMB 2 and 3 through libsmb2.

use std::ffi::{c_char, c_int, c_void, CStr, CString};

use crate::{fault, join, Entry, Fault, Listing, Share, Target};

/// `struct smb2_stat_64`.
#[repr(C)]
struct Stat {
    kind: u32,
    links: u32,
    inode: u64,
    size: u64,
    accessed: [u64; 2],
    modified: [u64; 2],
    changed: [u64; 2],
    born: [u64; 2],
    attributes: u32,
    reparse_tag: u32,
}

/// `struct smb2dirent`.
#[repr(C)]
struct Dirent {
    name: *const c_char,
    stat: Stat,
}

const TYPE_FILE: u32 = 0;
const TYPE_FOLDER: u32 = 1;
const ATTRIBUTE_HIDDEN: u32 = 0x2;
/// SMB2_NEGOTIATE_SIGNING_ENABLED.
const SIGNING_ENABLED: u16 = 1;
/// The library's own limit for an answer. The process's is what holds.
const ANSWER_SECONDS: c_int = 30;

extern "C" {
    fn smb2_init_context() -> *mut c_void;
    fn smb2_destroy_context(smb: *mut c_void);
    fn smb2_set_timeout(smb: *mut c_void, seconds: c_int);
    fn smb2_set_security_mode(smb: *mut c_void, mode: u16);
    fn smb2_set_user(smb: *mut c_void, user: *const c_char);
    fn smb2_set_password(smb: *mut c_void, password: *const c_char);
    fn smb2_connect_share(smb: *mut c_void, server: *const c_char, share: *const c_char, user: *const c_char) -> c_int;
    fn smb2_disconnect_share(smb: *mut c_void) -> c_int;
    fn smb2_get_error(smb: *mut c_void) -> *const c_char;
    fn smb2_get_nterror(smb: *mut c_void) -> c_int;
    fn smb2_opendir(smb: *mut c_void, path: *const c_char) -> *mut c_void;
    fn smb2_readdir(smb: *mut c_void, dir: *mut c_void) -> *const Dirent;
    fn smb2_closedir(smb: *mut c_void, dir: *mut c_void);
    fn smb2_open(smb: *mut c_void, path: *const c_char, flags: c_int) -> *mut c_void;
    fn smb2_close(smb: *mut c_void, file: *mut c_void) -> c_int;
    fn smb2_fstat(smb: *mut c_void, file: *mut c_void, stat: *mut Stat) -> c_int;
    fn smb2_read(smb: *mut c_void, file: *mut c_void, buffer: *mut u8, count: u32) -> c_int;
}

pub struct Smb {
    context: *mut c_void,
    file: *mut c_void,
    base: String,
}

fn c_string(text: &str) -> Result<CString, Fault> {
    CString::new(text).map_err(|_| Fault::Other("a name holds a zero byte".into()))
}

impl Smb {
    pub fn open(target: &Target) -> Result<Smb, Fault> {
        let folder = target.folder.trim_matches('/');
        let (share, base) = folder.split_once('/').unwrap_or((folder, ""));
        if share.is_empty() {
            return Err(Fault::NotFound("no share named".into()));
        }
        // An IPv6 address needs brackets for the library to find where it ends.
        let host = match target.host.contains(':') {
            true => format!("[{}]", target.host),
            false => target.host.clone(),
        };
        let server = c_string(&target.port.map_or(host.clone(), |port| format!("{host}:{port}")))?;
        let user = c_string(if target.user.is_empty() { "guest" } else { &target.user })?;
        let password = c_string(&target.password)?;
        let share = c_string(share)?;
        // SAFETY: the context is checked, and the library copies each string during the call it's given to.
        unsafe {
            let context = smb2_init_context();
            if context.is_null() {
                return Err(Fault::Other("no memory for a connection".into()));
            }
            let smb = Smb {
                context,
                file: std::ptr::null_mut(),
                base: base.to_string(),
            };
            smb2_set_timeout(context, ANSWER_SECONDS);
            smb2_set_security_mode(context, SIGNING_ENABLED);
            smb2_set_user(context, user.as_ptr());
            smb2_set_password(context, password.as_ptr());
            let result = smb2_connect_share(context, server.as_ptr(), share.as_ptr(), user.as_ptr());
            if result < 0 {
                return Err(smb.fault(result));
            }
            Ok(smb)
        }
    }

    fn fault(&self, errno: i32) -> Fault {
        // SAFETY: the library keeps the text until the next call on the context.
        let (text, status) = unsafe {
            let text = CStr::from_ptr(smb2_get_error(self.context))
                .to_string_lossy()
                .into_owned();
            (text, smb2_get_nterror(self.context) as u32)
        };
        match status {
            // Logon failure, account restriction, disabled, locked out, or expired, and a password that expired or
            // must be changed.
            0xC000_006D | 0xC000_006E | 0xC000_0072 | 0xC000_0234 | 0xC000_0193 | 0xC000_0071 | 0xC000_0224 => {
                Fault::SignIn(text)
            }
            // Bad network name, object name not found, and object path not found.
            0xC000_00CC | 0xC000_0034 | 0xC000_003A => Fault::NotFound(text),
            // Without a status the failure isn't the server's answer but the connection's.
            0 => match fault(errno, text) {
                Fault::Other(text) => Fault::Lost(text),
                known => known,
            },
            _ => fault(errno, text),
        }
    }

    fn path(&self, path: &str) -> Result<CString, Fault> {
        c_string(&join(&self.base, path))
    }

    fn close_file(&mut self) {
        if !self.file.is_null() {
            // SAFETY: the file is open on this context and forgotten here.
            unsafe { smb2_close(self.context, self.file) };
            self.file = std::ptr::null_mut();
        }
    }
}

impl Share for Smb {
    fn list(&mut self, folder: &str) -> Result<Listing, Fault> {
        let path = self.path(folder)?;
        let mut listing = Listing::default();
        // SAFETY: the folder is checked and closed after its last entry is copied.
        unsafe {
            let dir = smb2_opendir(self.context, path.as_ptr());
            if dir.is_null() {
                return Err(self.fault(0));
            }
            while let Some(entry) = smb2_readdir(self.context, dir).as_ref() {
                if !matches!(entry.stat.kind, TYPE_FILE | TYPE_FOLDER) || entry.stat.attributes & ATTRIBUTE_HIDDEN != 0
                {
                    continue;
                }
                let Ok(name) = CStr::from_ptr(entry.name).to_str() else {
                    continue;
                };
                let added = listing.add(Entry {
                    name: name.to_string(),
                    folder: entry.stat.kind == TYPE_FOLDER,
                    size: entry.stat.size,
                    modified: Some(entry.stat.modified[0] as i64),
                });
                if !added {
                    break;
                }
            }
            smb2_closedir(self.context, dir);
        }
        Ok(listing)
    }

    fn open(&mut self, file: &str) -> Result<(u64, Option<i64>), Fault> {
        self.close_file();
        let path = self.path(file)?;
        // SAFETY: the file is checked before use, and the zeroed struct is the library's.
        unsafe {
            self.file = smb2_open(self.context, path.as_ptr(), libc::O_RDONLY);
            if self.file.is_null() {
                return Err(self.fault(0));
            }
            let mut stat: Stat = std::mem::zeroed();
            let result = smb2_fstat(self.context, self.file, &mut stat);
            if result < 0 {
                return Err(self.fault(result));
            }
            Ok((stat.size, Some(stat.modified[0] as i64)))
        }
    }

    fn read(&mut self, buffer: &mut [u8]) -> Result<usize, Fault> {
        // SAFETY: the library writes at most the buffer's length into it.
        let got = unsafe { smb2_read(self.context, self.file, buffer.as_mut_ptr(), buffer.len() as u32) };
        if got < 0 {
            return Err(self.fault(got));
        }
        Ok(got as usize)
    }

    fn close(mut self: Box<Self>) {
        self.close_file();
        // SAFETY: the context is connected. Dropping it frees it.
        unsafe { smb2_disconnect_share(self.context) };
    }
}

impl Drop for Smb {
    fn drop(&mut self) {
        // SAFETY: the context is freed once, here.
        unsafe { smb2_destroy_context(self.context) };
    }
}
