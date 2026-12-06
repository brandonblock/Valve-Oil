//! Device files: ioctls that tests can answer, and OS error texts as the Python services reported them.
//!
//! The interface tests stand a regular file in for a device such as `/dev/fb0`, which answers no ioctl. Under
//! `VO_SERVICES_TEST_ROOT` (see [`crate::paths`]), [`ioctl`] answers a request the file refuses from the file beside
//! it named `<device>.ioctl-<request as 8 hex digits>`. A request with no such file fails as the device refused it,
//! and outside the tests every request goes to the device.

use std::io;
use std::os::fd::AsRawFd;
use std::path::Path;

use crate::paths::TEST_ROOT_ENV;

/// Run an ioctl that fills `buffer`, on `file` opened from `path`.
pub fn ioctl(file: &impl AsRawFd, path: &Path, request: u64, buffer: &mut [u8]) -> io::Result<()> {
    // The request's type differs between C libraries (int on musl, unsigned long on glibc and macOS).
    // SAFETY: the caller's buffer is as large as the structure the request fills.
    let result = unsafe { libc::ioctl(file.as_raw_fd(), request as _, buffer.as_mut_ptr()) };
    if result >= 0 {
        return Ok(());
    }
    let error = io::Error::last_os_error();
    if error.raw_os_error() != Some(libc::ENOTTY) || std::env::var_os(TEST_ROOT_ENV).is_none_or(|root| root.is_empty())
    {
        return Err(error);
    }
    let mut answer_path = path.as_os_str().to_owned();
    answer_path.push(format!(".ioctl-{request:08x}"));
    match std::fs::read(answer_path) {
        Ok(answer) => {
            let length = answer.len().min(buffer.len());
            buffer[..length].copy_from_slice(&answer[..length]);
            Ok(())
        }
        Err(_) => Err(error),
    }
}

/// An OS error's text as Python's `OSError.strerror` gives it on the printer (glibc's wording), without std's
/// " (os error N)".
pub fn strerror(error: &io::Error) -> String {
    let glibc = match error.raw_os_error() {
        Some(libc::EPERM) => "Operation not permitted",
        Some(libc::ENOENT) => "No such file or directory",
        Some(libc::EIO) => "Input/output error",
        Some(libc::ENXIO) => "No such device or address",
        Some(libc::EBADF) => "Bad file descriptor",
        Some(libc::EAGAIN) => "Resource temporarily unavailable",
        Some(libc::ENOMEM) => "Cannot allocate memory",
        Some(libc::EACCES) => "Permission denied",
        Some(libc::EBUSY) => "Device or resource busy",
        Some(libc::ENODEV) => "No such device",
        Some(libc::ENOTDIR) => "Not a directory",
        Some(libc::EISDIR) => "Is a directory",
        Some(libc::EINVAL) => "Invalid argument",
        Some(libc::ENOTTY) => "Inappropriate ioctl for device",
        Some(libc::EROFS) => "Read-only file system",
        _ => "",
    };
    if !glibc.is_empty() {
        return glibc.to_string();
    }
    let text = error.to_string();
    match text.rfind(" (os error ") {
        Some(index) => text[..index].to_string(),
        None => text,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn errors_read_as_glibc_words_them() {
        assert_eq!(
            strerror(&io::Error::from_raw_os_error(libc::ENOENT)),
            "No such file or directory"
        );
        assert_eq!(
            strerror(&io::Error::from_raw_os_error(libc::ENOTTY)),
            "Inappropriate ioctl for device"
        );
        assert!(!strerror(&io::Error::from_raw_os_error(libc::EPIPE)).contains("os error"));
        assert_eq!(strerror(&io::Error::other("plain")), "plain");
    }

    #[test]
    fn a_regular_file_refuses_an_ioctl_outside_the_tests() {
        let file = std::fs::File::open("Cargo.toml").unwrap();
        let mut buffer = [0u8; 160];
        let error = ioctl(&file, Path::new("Cargo.toml"), 0x4600, &mut buffer).unwrap_err();
        assert_eq!(error.raw_os_error(), Some(libc::ENOTTY));
    }
}
