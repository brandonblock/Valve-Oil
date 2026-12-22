//! Compiles the vendored SMB and NFS clients (`vendor/README.md`). Their calls to `socket` become calls to
//! `vo_share_socket` (`src/sockets.rs`), so every connection they open gets this crate's settings.

use std::fs;
use std::path::{Path, PathBuf};

/// The headers both libraries' configure steps look for, which musl, glibc, and macOS all have.
const HEADERS: &[&str] = &[
    "ARPA_INET_H",
    "ERRNO_H",
    "FCNTL_H",
    "INTTYPES_H",
    "NETDB_H",
    "NETINET_IN_H",
    "NETINET_TCP_H",
    "NET_IF_H",
    "POLL_H",
    "PWD_H",
    "SIGNAL_H",
    "STDINT_H",
    "STDIO_H",
    "STDLIB_H",
    "STRINGS_H",
    "STRING_H",
    "SYS_IOCTL_H",
    "SYS_SOCKET_H",
    "SYS_STATVFS_H",
    "SYS_STAT_H",
    "SYS_TIME_H",
    "SYS_TYPES_H",
    "SYS_UIO_H",
    "SYS_UTSNAME_H",
    "TIME_H",
    "UNISTD_H",
    "UTIME_H",
];

fn sources(folder: &Path) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = fs::read_dir(folder)
        .unwrap()
        .map(|entry| entry.unwrap().path())
        .filter(|path| path.extension().is_some_and(|extension| extension == "c"))
        .collect();
    found.sort();
    found
}

fn library(includes: &[PathBuf]) -> cc::Build {
    let linux = std::env::var("CARGO_CFG_TARGET_OS").unwrap() == "linux";
    let mut build = cc::Build::new();
    build
        .includes(includes)
        .define("socket", "vo_share_socket")
        .define("_FILE_OFFSET_BITS", "64")
        .define("HAVE_SOCKADDR_STORAGE", "1")
        .define("HAVE_STRUCT_ADDRINFO", "1")
        .define("HAVE_STRUCT_IOVEC", "1")
        .define("HAVE_LINGER", "1")
        .define("STDC_HEADERS", "1")
        .define("_U_", "__attribute__((unused))")
        .warnings(false);
    for header in HEADERS {
        build.define(&format!("HAVE_{header}"), "1");
    }
    if linux {
        build
            .define("_GNU_SOURCE", None)
            .define("HAVE_CLOCK_GETTIME", "1")
            .define("HAVE_CLOCK_MONOTONIC", "1")
            .define("HAVE_SYS_VFS_H", "1")
            .define("HAVE_SYS_SYSMACROS_H", "1")
            .define("HAVE_SYS_RANDOM_H", "1")
            .define("HAVE_GETRANDOM", "1");
    } else {
        build
            .define("HAVE_SOCKADDR_LEN", "1")
            .define("HAVE_ARC4RANDOM_BUF", "1");
    }
    build
}

fn main() {
    println!("cargo:rerun-if-changed=vendor");
    let vendor = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join("vendor");
    let smb = vendor.join("libsmb2");
    library(&[smb.join("include"), smb.join("include/smb2"), smb.join("lib")])
        .files(sources(&smb.join("lib")))
        .compile("vo_smb2");

    let nfs = vendor.join("libnfs");
    let folders = ["lib", "mount", "nfs", "nfs4", "nlm", "nsm", "portmap", "rquota"].map(|name| nfs.join(name));
    let mut includes = vec![nfs.join("include"), nfs.join("include/nfsc")];
    includes.extend(folders.iter().cloned());
    let mut build = library(&includes);
    for folder in &folders {
        build.files(sources(folder));
    }
    build.compile("vo_nfs");
}
