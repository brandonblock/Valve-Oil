//! A zip archive written to a file as Python's `zipfile` writes one to a seekable file: each member deflated at level 6
//! with its local header written first and its CRC and sizes filled in once its data is written, then the central
//! directory. A member is streamed through, so a large log never sits in memory.

use std::fs::File;
use std::io::{self, BufWriter, Seek, SeekFrom, Write};

use miniz_oxide::deflate::core::{
    compress, create_comp_flags_from_zip_params, CompressorOxide, TDEFLFlush, TDEFLStatus,
};

const LEVEL: i32 = 6;
/// Every member is a regular file only its owner reads and writes, so it unzips readable. Without the file type and
/// mode, unzip on Linux and macOS left the logs with no permissions at all.
const MEMBER_MODE: u32 = (0o100_000 | 0o600) << 16;

struct Central {
    name: String,
    time: u16,
    date: u16,
    crc: u32,
    compressed: u32,
    size: u32,
    external: u32,
    offset: u32,
}

pub struct ZipWriter {
    out: BufWriter<File>,
    entries: Vec<Central>,
}

/// A member being written.
pub struct Entry<'a> {
    zip: &'a mut ZipWriter,
    central: Central,
    crc: Crc,
    compressor: Box<CompressorOxide>,
    buffer: Vec<u8>,
    compressed: u64,
    size: u64,
}

impl ZipWriter {
    pub fn new(file: File) -> ZipWriter {
        ZipWriter {
            out: BufWriter::with_capacity(256 * 1024, file),
            entries: Vec::new(),
        }
    }

    /// A member with `data`, dated now, as `ZipFile.writestr` adds one.
    pub fn add_bytes(&mut self, name: &str, data: &[u8]) -> io::Result<()> {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|elapsed| elapsed.as_secs() as i64)
            .unwrap_or(0);
        let mut entry = self.start(name, now)?;
        entry.write(data)?;
        entry.finish()
    }

    /// Start a member dated `mtime`, seconds since 1970, in the printer's local time.
    pub fn start(&mut self, name: &str, mtime: i64) -> io::Result<Entry<'_>> {
        let offset = self.out.stream_position()?;
        let (time, date) = dos_time(mtime);
        let central = Central {
            name: name.to_string(),
            time,
            date,
            crc: 0,
            compressed: 0,
            size: 0,
            external: MEMBER_MODE,
            offset: u32::try_from(offset).map_err(|_| io::Error::other("the support bundle is too large"))?,
        };
        self.out.write_all(&local_header(&central))?;
        Ok(Entry {
            zip: self,
            central,
            crc: Crc::new(),
            compressor: Box::new(CompressorOxide::new(create_comp_flags_from_zip_params(LEVEL, -15, 0))),
            buffer: vec![0u8; 64 * 1024],
            compressed: 0,
            size: 0,
        })
    }

    /// Write the central directory and return the file.
    pub fn finish(mut self) -> io::Result<File> {
        let start = self.out.stream_position()?;
        for entry in &self.entries {
            let mut header = Vec::with_capacity(46 + entry.name.len());
            header.extend_from_slice(&0x0201_4b50u32.to_le_bytes());
            header.extend_from_slice(&(3u16 << 8 | 20).to_le_bytes());
            header.extend_from_slice(&20u16.to_le_bytes());
            header.extend_from_slice(&flags(&entry.name).to_le_bytes());
            header.extend_from_slice(&8u16.to_le_bytes());
            header.extend_from_slice(&entry.time.to_le_bytes());
            header.extend_from_slice(&entry.date.to_le_bytes());
            header.extend_from_slice(&entry.crc.to_le_bytes());
            header.extend_from_slice(&entry.compressed.to_le_bytes());
            header.extend_from_slice(&entry.size.to_le_bytes());
            header.extend_from_slice(&(entry.name.len() as u16).to_le_bytes());
            header.extend_from_slice(&[0; 8]);
            header.extend_from_slice(&entry.external.to_le_bytes());
            header.extend_from_slice(&entry.offset.to_le_bytes());
            header.extend_from_slice(entry.name.as_bytes());
            self.out.write_all(&header)?;
        }
        let end = self.out.stream_position()?;
        let count = self.entries.len() as u16;
        let mut record = Vec::with_capacity(22);
        record.extend_from_slice(&0x0605_4b50u32.to_le_bytes());
        record.extend_from_slice(&[0; 4]);
        record.extend_from_slice(&count.to_le_bytes());
        record.extend_from_slice(&count.to_le_bytes());
        record.extend_from_slice(&((end - start) as u32).to_le_bytes());
        record.extend_from_slice(&(start as u32).to_le_bytes());
        record.extend_from_slice(&0u16.to_le_bytes());
        self.out.write_all(&record)?;
        self.out.into_inner().map_err(|error| error.into_error())
    }
}

impl Entry<'_> {
    pub fn write(&mut self, data: &[u8]) -> io::Result<()> {
        self.crc.update(data);
        self.size += data.len() as u64;
        self.deflate(data, TDEFLFlush::None)
    }

    fn deflate(&mut self, mut data: &[u8], flush: TDEFLFlush) -> io::Result<()> {
        loop {
            let (status, used, produced) = compress(&mut self.compressor, data, &mut self.buffer, flush);
            self.zip.out.write_all(&self.buffer[..produced])?;
            self.compressed += produced as u64;
            data = &data[used..];
            match status {
                TDEFLStatus::Done => return Ok(()),
                TDEFLStatus::Okay if flush == TDEFLFlush::None && data.is_empty() => return Ok(()),
                TDEFLStatus::Okay if used > 0 || produced > 0 => {}
                _ => return Err(io::Error::other("the support bundle couldn't be compressed")),
            }
        }
    }

    /// Finish the member's data and fill in its CRC and sizes.
    pub fn finish(mut self) -> io::Result<()> {
        self.deflate(&[], TDEFLFlush::Finish)?;
        let too_large = || io::Error::other("a file in the support bundle is too large");
        self.central.crc = self.crc.value();
        self.central.compressed = u32::try_from(self.compressed).map_err(|_| too_large())?;
        self.central.size = u32::try_from(self.size).map_err(|_| too_large())?;
        let end = self.zip.out.stream_position()?;
        self.zip.out.seek(SeekFrom::Start(u64::from(self.central.offset)))?;
        self.zip.out.write_all(&local_header(&self.central))?;
        self.zip.out.seek(SeekFrom::Start(end))?;
        self.zip.entries.push(self.central);
        Ok(())
    }
}

fn flags(name: &str) -> u16 {
    if name.is_ascii() {
        0
    } else {
        0x800
    }
}

fn local_header(entry: &Central) -> Vec<u8> {
    let mut header = Vec::with_capacity(30 + entry.name.len());
    header.extend_from_slice(&0x0403_4b50u32.to_le_bytes());
    header.extend_from_slice(&20u16.to_le_bytes());
    header.extend_from_slice(&flags(&entry.name).to_le_bytes());
    header.extend_from_slice(&8u16.to_le_bytes());
    header.extend_from_slice(&entry.time.to_le_bytes());
    header.extend_from_slice(&entry.date.to_le_bytes());
    header.extend_from_slice(&entry.crc.to_le_bytes());
    header.extend_from_slice(&entry.compressed.to_le_bytes());
    header.extend_from_slice(&entry.size.to_le_bytes());
    header.extend_from_slice(&(entry.name.len() as u16).to_le_bytes());
    header.extend_from_slice(&0u16.to_le_bytes());
    header.extend_from_slice(entry.name.as_bytes());
    header
}

/// MS-DOS time and date in local time, from 1980 to 2107.
fn dos_time(seconds: i64) -> (u16, u16) {
    // SAFETY: localtime_r(3) fills the struct tm it is given.
    let local = unsafe {
        let mut local: libc::tm = std::mem::zeroed();
        libc::localtime_r(&(seconds as _), &mut local);
        local
    };
    let year = local.tm_year + 1900;
    if year < 1980 {
        return (0, (1 << 5) | 1);
    }
    let year = year.min(2107);
    let time = ((local.tm_hour as u16) << 11) | ((local.tm_min as u16) << 5) | ((local.tm_sec as u16) / 2);
    let date = (((year - 1980) as u16) << 9) | (((local.tm_mon + 1) as u16) << 5) | local.tm_mday as u16;
    (time, date)
}

struct Crc(u32);

impl Crc {
    fn new() -> Crc {
        Crc(!0)
    }

    fn update(&mut self, data: &[u8]) {
        static TABLE: std::sync::OnceLock<[u32; 256]> = std::sync::OnceLock::new();
        let table = TABLE.get_or_init(|| {
            let mut table = [0u32; 256];
            for (index, slot) in table.iter_mut().enumerate() {
                let mut value = index as u32;
                for _ in 0..8 {
                    value = if value & 1 != 0 {
                        0xEDB8_8320 ^ (value >> 1)
                    } else {
                        value >> 1
                    };
                }
                *slot = value;
            }
            table
        });
        let mut crc = self.0;
        for byte in data {
            crc = table[((crc ^ u32::from(*byte)) & 0xff) as usize] ^ (crc >> 8);
        }
        self.0 = crc;
    }

    fn value(&self) -> u32 {
        !self.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Read;

    #[test]
    fn members_inflate_back_to_what_was_written() {
        let path = std::env::temp_dir().join(format!("vo-zip-{}", std::process::id()));
        let file = File::options()
            .read(true)
            .write(true)
            .create(true)
            .truncate(true)
            .open(&path)
            .unwrap();
        let mut zip = ZipWriter::new(file);
        zip.add_bytes("printer-details.txt", b"Valve Oil: not installed\n")
            .unwrap();
        let big: Vec<u8> = (0..300_000u32)
            .flat_map(|n| format!("line {n}\n").into_bytes())
            .collect();
        let mut entry = zip.start("logs/klippy.log", 1_796_558_400).unwrap();
        for chunk in big.chunks(70_000) {
            entry.write(chunk).unwrap();
        }
        entry.finish().unwrap();
        zip.start("empty", 0).unwrap().finish().unwrap();
        let mut file = zip.finish().unwrap();
        let mut bytes = Vec::new();
        file.seek(SeekFrom::Start(0)).unwrap();
        file.read_to_end(&mut bytes).unwrap();
        std::fs::remove_file(&path).unwrap();
        // The second member: its local header, then its data, which inflates to what was written and matches its CRC.
        let second = bytes
            .windows(15)
            .position(|window| window == b"logs/klippy.log")
            .unwrap()
            - 30;
        let header = &bytes[second..second + 30];
        let compressed = u32::from_le_bytes(header[18..22].try_into().unwrap()) as usize;
        let size = u32::from_le_bytes(header[22..26].try_into().unwrap()) as usize;
        let crc = u32::from_le_bytes(header[14..18].try_into().unwrap());
        assert_eq!(size, big.len());
        let data = &bytes[second + 30 + 15..second + 30 + 15 + compressed];
        let inflated = miniz_oxide::inflate::decompress_to_vec(data).unwrap();
        assert_eq!(inflated, big);
        let mut check = Crc::new();
        check.update(&big);
        assert_eq!(check.value(), crc);
        assert_eq!(
            &bytes[bytes.len() - 22..bytes.len() - 18],
            &0x0605_4b50u32.to_le_bytes()
        );
        assert_eq!(
            u16::from_le_bytes(bytes[bytes.len() - 12..bytes.len() - 10].try_into().unwrap()),
            3
        );
        // Each member unzips as a regular file its owner can read: the central directory's external attributes.
        let modes: Vec<u32> = bytes
            .windows(4)
            .enumerate()
            .filter(|(_, window)| *window == 0x0201_4b50u32.to_le_bytes())
            .map(|(at, _)| u32::from_le_bytes(bytes[at + 38..at + 42].try_into().unwrap()))
            .collect();
        assert_eq!(modes, vec![MEMBER_MODE; 3]);
    }

    #[test]
    fn crc_is_zips() {
        let mut crc = Crc::new();
        crc.update(b"123456789");
        assert_eq!(crc.value(), 0xCBF4_3926);
    }
}
