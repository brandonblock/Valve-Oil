//! The print file list, its statistics, and the official filament list, answered for QIDI's Moonraker as QIDI's app
//! did.
//!
//! QIDI's extensions component serves /api/qidiclient/files/list, files/stats, and config/offical_filament_list by
//! asking the extension agent, which was QIDI's touchscreen app until Valve Oil patched that duty out of it. These
//! answers keep the app's result shapes: the same keys, sorted as the app's JSON library sorts them, the same strings
//! where the app sent strings, and the same time and weight forms.
//!
//! The file list holds every .gcode and .gcode.3mf file under printer_data/gcodes and printer_data/.cache, sorted by
//! path, so the copy of the current or last print in .cache is listed beside the original as the app lists it. A
//! .gcode.3mf file's plates come from Metadata/slice_info.config, with the bed type and nozzle from each plate's JSON
//! and the thumbnail sizes from its plate PNG. A plain .gcode file gets one plate with only what the app read from it:
//! the colors, types, and estimated time the slicer wrote in its comments. Each file is parsed once and kept until its
//! modification time or size changes. One request is answered at a time, each on its own thread, so the agent keeps
//! taking Moonraker's status meanwhile.
//!
//! The filament list is rebuilt from printer_data/config/officiall_filas_list.cfg with the color and vendor tables the
//! app carries compiled in, which differ from that file's own [colordict] and [vendor_list].

use std::borrow::Cow;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};

fn log(message: &str) {
    println!("vo_qidi_files: {message}");
}

const FILAMENT_LIST: &str = "config/officiall_filas_list.cfg";
const FILAMENT_COUNT: u32 = 50;
/// The app's compiled-in tables, which its answer carries instead of the cfg's sections of the same names.
const COLORDICT: [(&str, &str); 24] = [
    ("1", "#FAFAFA"),
    ("2", "#060606"),
    ("3", "#D9E3ED"),
    ("4", "#5CF30E"),
    ("5", "#63E492"),
    ("6", "#2850FF"),
    ("7", "#FF98FE"),
    ("8", "#DFD628"),
    ("9", "#228332"),
    ("10", "#99DEFF"),
    ("11", "#1714B0"),
    ("12", "#CEC0FE"),
    ("13", "#CADF4B"),
    ("14", "#1353AB"),
    ("15", "#5EA9FD"),
    ("16", "#A878FF"),
    ("17", "#FF7174"),
    ("18", "#FF362D"),
    ("19", "#E2DFCD"),
    ("20", "#898F8B"),
    ("21", "#6E3812"),
    ("22", "#CAC59F"),
    ("23", "#F28636"),
    ("24", "#B87F2B"),
];
const VENDOR_LIST: [(&str, &str); 9] = [
    ("1", "Anycubic"),
    ("2", "Bambu"),
    ("3", "Creality"),
    ("4", "Elegoo"),
    ("5", "Generic"),
    ("6", "HATCHBOX"),
    ("7", "Overture"),
    ("8", "Polymaker"),
    ("9", "QIDI"),
];

/// How much of a plain .gcode file is read for the slicer's comments: its header and its closing block.
const GCODE_HEAD_BYTES: u64 = 64 * 1024;
const GCODE_TAIL_BYTES: u64 = 512 * 1024;
const GCODE_COMMENTS: [(&str, &str); 3] = [
    ("filament_colour", "; filament_colour = "),
    ("filament_type", "; filament_type = "),
    ("estimated_time", "; estimated printing time (normal mode) = "),
];
/// The most a .gcode.3mf member the list reads may hold once inflated.
const MEMBER_LIMIT: usize = 64 * 1024 * 1024;
const SNAPSHOT_TTL: Duration = Duration::from_secs(1);

/// A JSON object from (key, value) pairs, sorted by key as the app's JSON objects serialize.
fn sorted<'a>(pairs: impl IntoIterator<Item = (&'a str, Value)>) -> Value {
    let ordered: BTreeMap<&str, Value> = pairs.into_iter().collect();
    Value::Object(
        ordered
            .into_iter()
            .map(|(key, value)| (key.to_string(), value))
            .collect(),
    )
}

fn hours_minutes(seconds: i64) -> (i64, i64) {
    (seconds.div_euclid(3600), seconds.rem_euclid(3600).div_euclid(60))
}

/// A plate's print time as the app writes it: whole minutes, no space, hours only when there are any.
fn compact_time(seconds: i64) -> String {
    match hours_minutes(seconds) {
        (0, minutes) => format!("{minutes}m"),
        (hours, minutes) => format!("{hours}h{minutes}m"),
    }
}

fn spaced_time(seconds: i64) -> String {
    match hours_minutes(seconds) {
        (0, minutes) => format!("{minutes}m"),
        (hours, minutes) => format!("{hours}h {minutes}m"),
    }
}

/// Seconds in a slicer's "1d 2h 3m 4s" time: each run of digits followed, after any spaces, by d, h, m, or s.
fn slicer_seconds(text: &str) -> i64 {
    let characters: Vec<char> = text.chars().collect();
    let mut total: i64 = 0;
    let mut at = 0;
    while at < characters.len() {
        if !characters[at].is_ascii_digit() {
            at += 1;
            continue;
        }
        let start = at;
        while at < characters.len() && characters[at].is_ascii_digit() {
            at += 1;
        }
        let digits: String = characters[start..at].iter().collect();
        let mut unit_at = at;
        while unit_at < characters.len() && characters[unit_at].is_whitespace() {
            unit_at += 1;
        }
        let unit = match characters.get(unit_at) {
            Some('d') => 86400,
            Some('h') => 3600,
            Some('m') => 60,
            Some('s') => 1,
            _ => continue,
        };
        let number: i64 = digits.parse().unwrap_or(i64::MAX);
        total = total.saturating_add(number.saturating_mul(unit));
        at = unit_at + 1;
    }
    total
}

/// The slicer's time to the minute, as the app shows it: `re.sub(r"\s+\d+s\s*$", "", text)` when the text has days,
/// hours, or minutes.
fn shown_time(estimated: &str) -> String {
    if !estimated.contains(['d', 'h', 'm']) {
        return estimated.to_string();
    }
    let trimmed = estimated.trim_end();
    let Some(before_s) = trimmed.strip_suffix('s') else {
        return estimated.to_string();
    };
    let without_digits = before_s.trim_end_matches(|character: char| character.is_ascii_digit());
    if without_digits.len() == before_s.len() {
        return estimated.to_string();
    }
    let without_space = without_digits.trim_end();
    if without_space.len() == without_digits.len() {
        return estimated.to_string();
    }
    without_space.to_string()
}

/// Python's float() of a string.
fn parse_float(text: &str) -> Option<f64> {
    let text = text.trim();
    let lowered = text.to_ascii_lowercase();
    let unsigned = lowered.trim_start_matches(['+', '-']);
    if matches!(unsigned, "inf" | "infinity" | "nan") {
        return text.parse().ok().or(Some(f64::NAN));
    }
    text.parse().ok()
}

/// Python's int(float(value)), or `default` for what it refuses.
pub(super) fn number(value: Option<&str>, default: i64) -> i64 {
    value
        .and_then(parse_float)
        .filter(|value| value.is_finite())
        .map(|value| value as i64)
        .unwrap_or(default)
}

fn grams(value: Option<&str>) -> String {
    match value.and_then(parse_float).filter(|value| value.is_finite()) {
        Some(weight) => format!("{}g", weight as i64),
        None => String::new(),
    }
}

/// Python's "%f".
fn percent_f(value: f64) -> String {
    if value.is_nan() {
        return "nan".into();
    }
    if value.is_infinite() {
        return if value > 0.0 { "inf" } else { "-inf" }.into();
    }
    format!("{value:.6}")
}

/// Python's str() of a JSON value.
fn python_str(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        Value::Null => "None".into(),
        Value::Number(number) if number.is_f64() => vo_common::pyjson::float_repr(number.as_f64().unwrap_or(0.0)),
        other => other.to_string(),
    }
}

/// Python's truth of a JSON value.
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(items) => !items.is_empty(),
    }
}

struct Plate {
    bed_type: String,
    colours: Vec<String>,
    types: Vec<String>,
    weight: String,
    nozzle: String,
    index: String,
    seconds: i64,
    extruders: Vec<String>,
    print_time: Option<String>,
}

impl Plate {
    fn value(&self) -> Value {
        json!({
            "bed_type": self.bed_type,
            "filament_colour": self.colours.join(";"),
            "filament_type": self.types.join(";"),
            "filament_weight": self.weight,
            "nozzle_diameter": self.nozzle,
            "plate_index": self.index,
            "print_time": self.print_time.clone().unwrap_or_else(|| compact_time(self.seconds)),
            "print_time_seconds": self.seconds,
            "used_extruders": self.extruders.join(";"),
        })
    }
}

fn entry(
    path: &str,
    extension: &str,
    plates: &[Plate],
    objects: Vec<Value>,
    thumbnails: Vec<Value>,
    show: String,
) -> Value {
    let filename = path.rsplit('/').next().unwrap_or(path);
    json!({
        "extension": extension,
        "filename": filename,
        "filepath": path,
        "plate_count": plates.len().to_string(),
        "plates": plates.iter().map(Plate::value).collect::<Vec<_>>(),
        "print_objects": objects,
        "show_filament_weight": plates.first().map(|plate| plate.weight.clone()).unwrap_or_default(),
        "show_print_time": show,
        "thumbnails": thumbnails,
    })
}

// ---- .gcode.3mf -------------------------------------------------------------------------------------------------------

/// The ZIP archive a .gcode.3mf file is, read as Python's zipfile reads it: the central directory (with ZIP64), and
/// stored or deflated members checked against their CRC-32.
pub(crate) mod zip {
    use super::*;

    pub struct Member {
        pub name: String,
        flags: u16,
        method: u16,
        crc: u32,
        compressed: u64,
        pub size: u64,
        offset: u64,
        raw_name: Vec<u8>,
    }

    pub struct Archive {
        file: File,
        pub members: Vec<Member>,
    }

    fn u16_at(bytes: &[u8], at: usize) -> u16 {
        u16::from_le_bytes([bytes[at], bytes[at + 1]])
    }

    fn u32_at(bytes: &[u8], at: usize) -> u32 {
        u32::from_le_bytes(bytes[at..at + 4].try_into().expect("4 bytes"))
    }

    fn u64_at(bytes: &[u8], at: usize) -> u64 {
        u64::from_le_bytes(bytes[at..at + 8].try_into().expect("8 bytes"))
    }

    fn bad(message: &str) -> String {
        message.to_string()
    }

    fn read_at(file: &mut File, offset: u64, length: usize) -> Result<Vec<u8>, String> {
        file.seek(SeekFrom::Start(offset)).map_err(|error| error.to_string())?;
        let mut buffer = vec![0u8; length];
        file.read_exact(&mut buffer).map_err(|_| bad("Truncated file header"))?;
        Ok(buffer)
    }

    fn crc32(bytes: &[u8]) -> u32 {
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
        let mut crc = !0u32;
        for byte in bytes {
            crc = table[((crc ^ u32::from(*byte)) & 0xff) as usize] ^ (crc >> 8);
        }
        !crc
    }

    fn decode_name(raw: &[u8], flags: u16) -> String {
        if flags & 0x800 != 0 || raw.is_ascii() {
            return String::from_utf8_lossy(raw).into_owned();
        }
        // Without the UTF-8 flag the name is code page 437, which differs from Latin-1 only above 0x7f; such names
        // never match the members the list reads.
        raw.iter().map(|byte| char::from(*byte)).collect()
    }

    impl Archive {
        pub fn open(path: &Path) -> Result<Archive, String> {
            let mut file = File::open(path).map_err(|error| error.to_string())?;
            let length = file.metadata().map_err(|error| error.to_string())?.len();
            let signature = [0x50, 0x4b, 0x05, 0x06];
            let mut end = |tail_length: u64| {
                read_at(&mut file, length - tail_length, tail_length as usize)
                    .map_err(|_| bad("File is not a zip file"))
            };
            // The end record is the file's last 22 bytes, unless a comment of up to 64 KB follows it.
            let mut tail = end(length.min(22))?;
            let found = if tail.len() == 22 && tail.starts_with(&signature) {
                Some(0)
            } else {
                tail = end(length.min(22 + 65535))?;
                tail.windows(4).rposition(|window| window == signature)
            };
            let Some(start) = found.filter(|start| start + 22 <= tail.len()) else {
                return Err(bad("File is not a zip file"));
            };
            let record = &tail[start..start + 22];
            let mut location = length - tail.len() as u64 + start as u64;
            let mut entries = u64::from(u16_at(record, 10));
            let mut directory_size = u64::from(u32_at(record, 12));
            let mut directory_offset = u64::from(u32_at(record, 16));
            // ZIP64: a locator just before the end record, and the ZIP64 end record just before that.
            if location >= 20 {
                let locator = read_at(&mut file, location - 20, 20)?;
                if u32_at(&locator, 0) == 0x0706_4b50 && location >= 76 {
                    let record = read_at(&mut file, location - 76, 56)?;
                    if u32_at(&record, 0) != 0x0606_4b50 {
                        return Err(bad("Corrupt zip64 end of central directory record"));
                    }
                    entries = u64_at(&record, 32);
                    directory_size = u64_at(&record, 40);
                    directory_offset = u64_at(&record, 48);
                    location -= 76;
                }
            }
            // Bytes in front of the archive, as Python allows.
            let concat = location
                .checked_sub(directory_size + directory_offset)
                .ok_or_else(|| bad("Bad offset for central directory"))?;
            let directory = read_at(&mut file, directory_offset + concat, directory_size as usize)
                .map_err(|_| bad("Bad central directory"))?;
            let mut members = Vec::with_capacity(entries.min(65536) as usize);
            let mut at = 0usize;
            while at < directory.len() {
                if directory.len() - at < 46 || u32_at(&directory, at) != 0x0201_4b50 {
                    return Err(bad("Bad magic number for central directory"));
                }
                let header = &directory[at..at + 46];
                let flags = u16_at(header, 8);
                let method = u16_at(header, 10);
                let crc = u32_at(header, 16);
                let mut compressed = u64::from(u32_at(header, 20));
                let mut size = u64::from(u32_at(header, 24));
                let name_length = usize::from(u16_at(header, 28));
                let extra_length = usize::from(u16_at(header, 30));
                let comment_length = usize::from(u16_at(header, 32));
                let mut offset = u64::from(u32_at(header, 42));
                let end = at + 46 + name_length + extra_length + comment_length;
                if end > directory.len() {
                    return Err(bad("Bad central directory"));
                }
                let raw_name = directory[at + 46..at + 46 + name_length].to_vec();
                let mut extra = &directory[at + 46 + name_length..at + 46 + name_length + extra_length];
                while extra.len() >= 4 {
                    let id = u16_at(extra, 0);
                    let length = usize::from(u16_at(extra, 2));
                    if 4 + length > extra.len() {
                        return Err(bad("Corrupt extra field"));
                    }
                    if id == 1 {
                        let mut field = &extra[4..4 + length];
                        for value in [&mut size, &mut compressed, &mut offset] {
                            if *value == 0xFFFF_FFFF {
                                if field.len() < 8 {
                                    return Err(bad("Corrupt extra field 0001"));
                                }
                                *value = u64_at(field, 0);
                                field = &field[8..];
                            }
                        }
                    }
                    extra = &extra[4 + length..];
                }
                members.push(Member {
                    name: decode_name(&raw_name, flags),
                    flags,
                    method,
                    crc,
                    compressed,
                    size,
                    offset: offset + concat,
                    raw_name,
                });
                at = end;
            }
            Ok(Archive { file, members })
        }

        /// The member of that name, the last one when the archive has more.
        pub fn member(&self, name: &str) -> Option<&Member> {
            self.members.iter().rev().find(|member| member.name == name)
        }

        pub fn read(&mut self, name: &str) -> Result<Vec<u8>, String> {
            self.read_limited(name, MEMBER_LIMIT)
        }

        /// The member's content, refused when it holds more than `limit` bytes, compressed or inflated.
        pub fn read_limited(&mut self, name: &str, limit: usize) -> Result<Vec<u8>, String> {
            let member = self
                .members
                .iter()
                .rev()
                .find(|member| member.name == name)
                .ok_or_else(|| format!("There is no item named '{name}' in the archive"))?;
            let (offset, compressed, size, method, flags, crc) = (
                member.offset,
                member.compressed,
                member.size,
                member.method,
                member.flags,
                member.crc,
            );
            let raw_name = member.raw_name.clone();
            let header = read_at(&mut self.file, offset, 30)?;
            if u32_at(&header, 0) != 0x0403_4b50 {
                return Err(bad("Bad magic number for file header"));
            }
            let name_length = usize::from(u16_at(&header, 26));
            let extra_length = u64::from(u16_at(&header, 28));
            let local_name = read_at(&mut self.file, offset + 30, name_length)?;
            if local_name != raw_name {
                return Err(format!("File name in directory '{name}' and header differ"));
            }
            if flags & 1 != 0 {
                return Err(format!("File '{name}' is encrypted"));
            }
            if compressed as usize > limit || size as usize > limit {
                return Err(format!("'{name}' is too large to read"));
            }
            let data = read_at(
                &mut self.file,
                offset + 30 + name_length as u64 + extra_length,
                compressed as usize,
            )?;
            let content = match method {
                0 => data,
                8 => miniz_oxide::inflate::decompress_to_vec_with_limit(&data, limit)
                    .map_err(|error| format!("Error -3 while decompressing data: {error:?}"))?,
                other => return Err(format!("compression type {other}")),
            };
            if crc32(&content) != crc {
                return Err(format!("Bad CRC-32 for file '{name}'"));
            }
            Ok(content)
        }
    }

    #[cfg(test)]
    mod tests {
        #[test]
        fn crc32_is_zips() {
            assert_eq!(super::crc32(b"123456789"), 0xCBF4_3926);
        }
    }
}

pub(super) fn xml_children<'a, 'input>(
    node: roxmltree::Node<'a, 'input>,
    tag: &'static str,
) -> impl Iterator<Item = roxmltree::Node<'a, 'input>> + 'a {
    node.children().filter(move |child| {
        child.is_element() && child.tag_name().namespace().is_none() && child.tag_name().name() == tag
    })
}

/// The list entry for a .gcode.3mf file. What the app read before something in the file failed is kept, as the app
/// kept it.
fn parse_3mf(path: &str) -> Value {
    let mut plates: Vec<Plate> = Vec::new();
    let mut objects = Vec::new();
    let mut thumbnails = Vec::new();
    if let Err(error) = read_3mf(Path::new(path), &mut plates, &mut objects, &mut thumbnails) {
        log(&format!("could not read {path}: {error}"));
    }
    let show = plates
        .first()
        .map(|plate| spaced_time(plate.seconds))
        .unwrap_or_default();
    entry(path, ".3mf", &plates, objects, thumbnails, show)
}

fn read_3mf(
    path: &Path,
    plates: &mut Vec<Plate>,
    objects: &mut Vec<Value>,
    thumbnails: &mut Vec<Value>,
) -> Result<(), String> {
    let mut archive = zip::Archive::open(path)?;
    let config = archive.read("Metadata/slice_info.config")?;
    let text = std::str::from_utf8(&config).map_err(|error| format!("not well-formed: {error}"))?;
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let options = roxmltree::ParsingOptions {
        allow_dtd: true,
        ..roxmltree::ParsingOptions::default()
    };
    let document = roxmltree::Document::parse_with_options(text, options).map_err(|error| error.to_string())?;
    let all_plates = document
        .root_element()
        .descendants()
        .filter(|node| node.is_element() && node.tag_name().namespace().is_none() && node.tag_name().name() == "plate");
    for plate in all_plates {
        let mut metadata: HashMap<String, Option<String>> = HashMap::new();
        for item in xml_children(plate, "metadata") {
            let key = item.attribute("key").map(str::to_string);
            let value = item.attribute("value").map(str::to_string);
            metadata.insert(key.unwrap_or_default(), value);
        }
        let meta = |key: &str| metadata.get(key).and_then(|value| value.as_deref());
        let index = number(meta("index"), plates.len() as i64 + 1).to_string();
        let json_name = format!("Metadata/plate_{index}.json");
        let mut details = Map::new();
        if archive.member(&json_name).is_some() {
            let bytes = archive.read(&json_name)?;
            if let Ok(Value::Object(object)) = serde_json::from_slice::<Value>(&bytes) {
                details = object;
            }
        }
        let nozzle: Option<Value> = match details.get("nozzle_diameter") {
            Some(Value::Null) | None => meta("nozzle_diameters")
                .and_then(|value| value.split(' ').next())
                .filter(|value| !value.is_empty())
                .map(|value| Value::String(value.to_string())),
            Some(value) => Some(value.clone()),
        };
        let filaments: Vec<_> = xml_children(plate, "filament").collect();
        let nozzle = match nozzle {
            None => String::new(),
            Some(Value::Number(value)) => percent_f(value.as_f64().unwrap_or(0.0)),
            Some(Value::Bool(flag)) => percent_f(f64::from(u8::from(flag))),
            Some(Value::String(text)) => match parse_float(&text) {
                Some(value) => percent_f(value),
                None => return Err(format!("could not convert string to float: '{text}'")),
            },
            Some(other) => return Err(format!("float() argument must be a string or a number, not {other}")),
        };
        plates.push(Plate {
            bed_type: details
                .get("bed_type")
                .filter(|value| truthy(value))
                .map(python_str)
                .unwrap_or_default(),
            colours: filaments
                .iter()
                .map(|item| item.attribute("color").unwrap_or("").to_string())
                .collect(),
            types: filaments
                .iter()
                .map(|item| item.attribute("type").unwrap_or("").to_string())
                .collect(),
            weight: grams(meta("weight")),
            nozzle,
            index: index.clone(),
            seconds: number(meta("prediction"), 0),
            extruders: filaments
                .iter()
                .map(|item| (number(item.attribute("id"), 1) - 1).to_string())
                .collect(),
            print_time: None,
        });
        for item in xml_children(plate, "object") {
            objects.push(json!({
                "identify_id": number(item.attribute("identify_id"), 0),
                // The app upper-cases object names a byte at a time, leaving letters outside ASCII as they are.
                "name": item.attribute("name").unwrap_or("").to_ascii_uppercase(),
                "skipped": item.attribute("skipped").unwrap_or("").to_lowercase() == "true",
            }));
        }
        if let Some(png) = archive.member(&format!("Metadata/plate_{index}.png")) {
            let number: i64 = index.parse().unwrap_or(0);
            thumbnails.push(json!({"data_size": png.size, "height": number, "width": -number}));
        }
    }
    Ok(())
}

// ---- .gcode -----------------------------------------------------------------------------------------------------------

/// Where Python's str.splitlines() breaks a line.
fn breaks_line(character: char) -> bool {
    matches!(
        character,
        '\n' | '\r' | '\u{b}' | '\u{c}' | '\u{1c}' | '\u{1d}' | '\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}'
    )
}

/// Add the first of each comment `block` has to those `found` before it. Moves are most of a file, so this goes from
/// one `;` to the next rather than line by line.
fn find_comments(block: &[u8], found: &mut HashMap<&'static str, String>) {
    // from_utf8 passes over ASCII far faster than from_utf8_lossy.
    let text = std::str::from_utf8(block).map_or_else(|_| String::from_utf8_lossy(block), Cow::Borrowed);
    let mut at = 0;
    while let Some(offset) = text[at..].find(';') {
        let start = at + offset;
        at = start + 1;
        if !text[..start].chars().next_back().is_none_or(breaks_line) {
            continue;
        }
        for (key, prefix) in GCODE_COMMENTS {
            if !found.contains_key(key) && text[start..].starts_with(prefix) {
                let line = text[start..].split(breaks_line).next().unwrap_or("");
                // The app keeps the space after "=".
                found.insert(key, line[prefix.len() - 1..].to_string());
                // Only the first of each counts, so the rest needn't be read.
                if found.len() == GCODE_COMMENTS.len() {
                    return;
                }
            }
        }
    }
}

fn gcode_comments(path: &str) -> HashMap<&'static str, String> {
    let mut found = HashMap::new();
    let read = (|| -> std::io::Result<()> {
        let mut file = File::open(path)?;
        let size = file.metadata()?.len();
        let mut block = Vec::new();
        (&mut file).take(GCODE_HEAD_BYTES).read_to_end(&mut block)?;
        find_comments(&block, &mut found);
        if size > GCODE_HEAD_BYTES && found.len() < GCODE_COMMENTS.len() {
            file.seek(SeekFrom::Start(
                GCODE_HEAD_BYTES.max(size.saturating_sub(GCODE_TAIL_BYTES)),
            ))?;
            block.clear();
            file.read_to_end(&mut block)?;
            find_comments(&block, &mut found);
        }
        Ok(())
    })();
    if let Err(error) = read {
        log(&format!("could not read {path}: {error}"));
        found.clear();
    }
    found
}

/// The list entry for a plain .gcode file: one plate with what the app read from the slicer's comments.
fn parse_gcode(path: &str) -> Value {
    let comments = gcode_comments(path);
    let estimated = comments.get("estimated_time").cloned().unwrap_or_default();
    let colours = comments
        .get("filament_colour")
        .map(|value| value.trim().to_string())
        .unwrap_or_default();
    let types = comments
        .get("filament_type")
        .map(|value| value.trim().to_string())
        .unwrap_or_default();
    let plate = Plate {
        bed_type: String::new(),
        colours: if colours.is_empty() { vec![] } else { vec![colours] },
        types: if types.is_empty() { vec![] } else { vec![types] },
        weight: String::new(),
        nozzle: String::new(),
        index: "1".into(),
        seconds: slicer_seconds(&estimated),
        extruders: vec![],
        print_time: None,
    };
    entry(path, ".gcode", &[plate], vec![], vec![], shown_time(&estimated))
}

fn extension(name: &str) -> Option<&'static str> {
    if name.ends_with(".gcode.3mf") {
        Some(".3mf")
    } else if name.ends_with(".gcode") {
        Some(".gcode")
    } else {
        None
    }
}

/// Moonraker's folders of pictures, a folder for each .gcode.3mf file among them, which hold no print files.
const PICTURES: &str = ".thumbs";

/// Python's os.walk: folders before what is in them, without following links to folders, or going into [`PICTURES`].
pub(super) fn walk(folder: &Path, found: &mut Vec<(String, &'static str)>) {
    let Ok(entries) = std::fs::read_dir(folder) else {
        return;
    };
    let mut folders = Vec::new();
    for entry in entries.flatten() {
        let path = entry.path();
        // The entry's own type needs no stat; a link is a folder when what it links to is one.
        let kind = entry.file_type();
        let is_link = kind.as_ref().is_ok_and(|kind| kind.is_symlink());
        let is_folder = match kind {
            Ok(kind) if !is_link => kind.is_dir(),
            _ => std::fs::metadata(&path).is_ok_and(|metadata| metadata.is_dir()),
        };
        if is_folder {
            if !is_link && entry.file_name() != PICTURES {
                folders.push(path);
            }
            continue;
        }
        let Some(name) = entry.file_name().to_str().map(str::to_string) else {
            log(&format!(
                "skipping a file whose name is not UTF-8 in {}",
                folder.display()
            ));
            continue;
        };
        let Some(extension) = extension(&name) else {
            continue;
        };
        match path.to_str() {
            Some(path) => found.push((path.to_string(), extension)),
            None => log(&format!(
                "skipping a file whose name is not UTF-8 in {}",
                folder.display()
            )),
        }
    }
    folders.sort();
    for path in folders {
        walk(&path, found);
    }
}

#[derive(Default)]
struct Cache {
    /// Each file's entry with the modification time and size it was parsed at, sorted by path as the list is.
    files: BTreeMap<String, ((i64, u64), Value)>,
    filaments: Option<(Option<(i64, u64)>, Value)>,
    snapshot: Option<Snapshot>,
}

/// When [`Cache::files`] was last brought up to date, and its statistics.
struct Snapshot {
    created: Instant,
    root: PathBuf,
    stats: Value,
}

#[derive(Default)]
pub struct Files {
    cache: Mutex<Cache>,
}

fn stamp(metadata: &std::fs::Metadata) -> (i64, u64) {
    (
        metadata.mtime() * 1_000_000_000 + metadata.mtime_nsec(),
        metadata.size(),
    )
}

impl Files {
    /// Bring every listed file's entry up to date.
    fn scan(&self, cache: &mut Cache, printer_data: &Path) {
        let mut paths = Vec::new();
        for root in [".cache", "gcodes"] {
            walk(&printer_data.join(root), &mut paths);
        }
        let mut seen = HashSet::new();
        for (path, extension) in paths {
            let Ok(metadata) = std::fs::metadata(&path) else {
                continue;
            };
            let key = stamp(&metadata);
            if cache.files.get(&path).is_none_or(|(known, _)| *known != key) {
                let value = if extension == ".3mf" {
                    parse_3mf(&path)
                } else {
                    parse_gcode(&path)
                };
                cache.files.insert(path.clone(), (key, value));
            }
            seen.insert(path);
        }
        cache.files.retain(|path, _| seen.contains(path));
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Cache> {
        self.cache.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn snapshot<'a>(&self, cache: &'a mut Cache, printer_data: &Path) -> &'a Snapshot {
        let current = cache
            .snapshot
            .as_ref()
            .is_some_and(|snapshot| snapshot.root == printer_data && snapshot.created.elapsed() < SNAPSHOT_TTL);
        if !current {
            self.scan(cache, printer_data);
            let mut types: Vec<(String, i64)> = Vec::new();
            let (mut weight, mut seconds, mut plates) = (0.0f64, 0.0f64, 0i64);
            for (_, entry) in cache.files.values() {
                let kind = entry["extension"].as_str().unwrap_or("");
                match types.iter_mut().find(|(known, _)| known == kind) {
                    Some((_, count)) => *count += 1,
                    None => types.push((kind.to_string(), 1)),
                }
                weight += leading_number(entry["show_filament_weight"].as_str().unwrap_or(""));
                plates += number(entry["plate_count"].as_str(), 0);
                if let Some(first) = entry["plates"].get(0) {
                    seconds += first["print_time_seconds"].as_f64().unwrap_or(0.0);
                }
            }
            let stats = json!({
                "file_types": sorted(types.iter().map(|(kind, count)| (kind.as_str(), json!(count)))),
                "root_path": printer_data.join("gcodes").to_string_lossy(),
                "total_filament_weight_grams": weight,
                "total_files": cache.files.len(),
                "total_plates": plates,
                "total_print_time_seconds": seconds,
            });
            cache.snapshot = Some(Snapshot {
                created: Instant::now(),
                root: printer_data.to_path_buf(),
                stats,
            });
        }
        cache.snapshot.as_ref().expect("snapshot just built")
    }

    pub fn invalidate(&self) {
        self.lock().snapshot = None;
    }

    pub fn list(&self, printer_data: &Path) -> Value {
        let mut cache = self.lock();
        self.snapshot(&mut cache, printer_data);
        Value::Array(cache.files.values().map(|(_, entry)| entry.clone()).collect())
    }

    /// The app's statistics over its file list: plate 1's time and weight only, .cache copies included.
    pub fn stats(&self, printer_data: &Path) -> Value {
        let mut cache = self.lock();
        self.snapshot(&mut cache, printer_data).stats.clone()
    }

    /// The app's official filament list, read again when the cfg changes.
    pub fn filament_list(&self, printer_data: &Path) -> Value {
        let path = printer_data.join(FILAMENT_LIST);
        let key = std::fs::metadata(&path).ok().map(|metadata| stamp(&metadata));
        let mut cache = self.lock();
        if let Some((known, value)) = &cache.filaments {
            if *known == key {
                return value.clone();
            }
        }
        let value = filament_list(&path);
        cache.filaments = Some((key, value.clone()));
        value
    }
}

/// `re.match(r"\s*(\d+(?:\.\d+)?)", text)`'s number, or 0.
fn leading_number(text: &str) -> f64 {
    let text = text.trim_start();
    let digits = text.len() - text.trim_start_matches(|c: char| c.is_ascii_digit()).len();
    if digits == 0 {
        return 0.0;
    }
    let mut end = digits;
    if let Some(rest) = text[digits..].strip_prefix('.') {
        let fraction = rest.len() - rest.trim_start_matches(|c: char| c.is_ascii_digit()).len();
        if fraction > 0 {
            end = digits + 1 + fraction;
        }
    }
    text[..end].parse().unwrap_or(0.0)
}

/// A Klipper-style cfg file's sections: {section: {key: value}}.
fn read_cfg(path: &Path) -> std::io::Result<HashMap<String, HashMap<String, String>>> {
    let bytes = std::fs::read(path)?;
    let text = String::from_utf8_lossy(&bytes)
        .replace("\r\n", "\n")
        .replace('\r', "\n");
    let mut sections: HashMap<String, HashMap<String, String>> = HashMap::new();
    let mut current: Option<String> = None;
    for raw in text.split('\n') {
        let line = raw.trim();
        if line.is_empty() || line.starts_with(['#', ';']) {
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') && line.len() >= 2 {
            let name = line[1..line.len() - 1].trim().to_string();
            sections.entry(name.clone()).or_default();
            current = Some(name);
            continue;
        }
        let Some(section) = &current else {
            continue;
        };
        let Some(separator) = line.find(['=', ':']).filter(|separator| *separator > 0) else {
            continue;
        };
        let key = line[..separator].trim().to_lowercase();
        let value = line[separator + 1..].trim().to_string();
        sections
            .get_mut(section)
            .expect("the current section")
            .insert(key, value);
    }
    Ok(sections)
}

/// The app's official filament list from officiall_filas_list.cfg and its compiled-in tables.
fn filament_list(path: &Path) -> Value {
    let sections = read_cfg(path).unwrap_or_else(|error| {
        log(&format!("could not read {}: {error}", path.display()));
        HashMap::new()
    });
    let mut keys: Vec<String> = (1..=FILAMENT_COUNT).map(|number| number.to_string()).collect();
    keys.sort();
    let mut result: Vec<(&str, Value)> = Vec::new();
    for (field, numeric) in [
        ("box_max_temp", true),
        ("box_min_temp", true),
        ("filament", false),
        ("max_temp", true),
        ("min_temp", true),
        ("type", false),
    ] {
        let mut values = Map::new();
        for key in &keys {
            let value = sections
                .get(&format!("fila{key}"))
                .and_then(|section| section.get(field))
                .map(String::as_str)
                .unwrap_or("");
            values.insert(
                key.clone(),
                if numeric {
                    json!(number(Some(value), 0))
                } else {
                    json!(value)
                },
            );
        }
        result.push((field, Value::Object(values)));
    }
    result.push((
        "colordict",
        sorted(COLORDICT.iter().map(|(key, value)| (*key, json!(value)))),
    ));
    result.push((
        "vendor_list",
        sorted(VENDOR_LIST.iter().map(|(key, value)| (*key, json!(value)))),
    ));
    sorted(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;
    use std::thread;

    fn test_data() -> PathBuf {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let path = std::env::temp_dir().join(format!(
            "vo-qidi-files-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        std::fs::create_dir_all(path.join("gcodes")).unwrap();
        path
    }

    #[test]
    fn one_ordered_snapshot_serves_list_and_stats_until_invalidated_or_expired() {
        let root = test_data();
        let files = Arc::new(Files::default());
        assert_eq!(files.list(&root), json!([]));
        for index in 0..1000 {
            std::fs::write(
                root.join("gcodes").join(format!("part-{index:04}.gcode")),
                "; estimated printing time (normal mode) = 1m\n",
            )
            .unwrap();
        }
        files.invalidate();
        let list_worker = {
            let files = Arc::clone(&files);
            let root = root.clone();
            thread::spawn(move || files.list(&root))
        };
        let stats_worker = {
            let files = Arc::clone(&files);
            let root = root.clone();
            thread::spawn(move || files.stats(&root))
        };
        let list = list_worker.join().unwrap();
        let concurrent_stats = stats_worker.join().unwrap();
        assert_eq!(list.as_array().unwrap().len(), 1000);
        assert_eq!(concurrent_stats["total_files"], 1000);
        let stats = files.stats(&root);
        assert_eq!(stats["total_files"], 1000);

        std::fs::write(root.join("gcodes/new.gcode"), "").unwrap();
        assert_eq!(
            files.list(&root).as_array().unwrap().len(),
            1000,
            "snapshot is reused within its tick"
        );
        files.invalidate();
        assert_eq!(
            files.list(&root).as_array().unwrap().len(),
            1001,
            "Moonraker notification invalidates it"
        );
        std::fs::write(root.join("gcodes/external.gcode"), "").unwrap();
        thread::sleep(SNAPSHOT_TTL + Duration::from_millis(20));
        assert_eq!(
            files.list(&root).as_array().unwrap().len(),
            1002,
            "unnotified changes expire"
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn times_read_as_the_apps() {
        assert_eq!(compact_time(10487), "2h54m");
        assert_eq!(compact_time(1999), "33m");
        assert_eq!(spaced_time(10487), "2h 54m");
        assert_eq!(slicer_seconds(" 8h 44m 3s"), 31443);
        assert_eq!(slicer_seconds("1d 2h"), 93600);
        assert_eq!(slicer_seconds("12 s 3x"), 12);
        assert_eq!(shown_time(" 8h 44m 3s"), " 8h 44m");
        assert_eq!(shown_time(" 44m 3s  "), " 44m");
        assert_eq!(shown_time(" 3s"), " 3s");
        assert_eq!(shown_time("1h 2m"), "1h 2m");
        assert_eq!(shown_time("1h3s"), "1h3s");
    }

    #[test]
    fn numbers_read_as_pythons() {
        assert_eq!(number(Some("76.95"), 0), 76);
        assert_eq!(number(Some(" 3 "), 0), 3);
        assert_eq!(number(Some("x"), 7), 7);
        assert_eq!(number(None, 7), 7);
        assert_eq!(number(Some("nan"), 7), 7);
        assert_eq!(grams(Some("4.98")), "4g");
        assert_eq!(grams(None), "");
        assert_eq!(leading_number(" 76g"), 76.0);
        assert_eq!(leading_number("4.5g"), 4.5);
        assert_eq!(leading_number("4.g"), 4.0);
        assert_eq!(leading_number("g"), 0.0);
    }

    #[test]
    fn comments_are_found_at_the_start_of_pythons_lines() {
        let found = |text: &[u8]| {
            let mut found = HashMap::new();
            find_comments(text, &mut found);
            found.get("filament_type").cloned()
        };
        for text in [
            "; filament_type = PLA\nG28",
            "G1 X1 ; move\r\n; filament_type = PLA\r\nG28",
            "G28\r; filament_type = PLA\rG28",
            "é\u{85}; filament_type = PLA\u{2028}G28",
            "G28\n\n; filament_type = PLA\n; filament_type = ABS",
            "G28\u{b}; filament_type = PLA",
        ] {
            assert_eq!(found(text.as_bytes()).as_deref(), Some(" PLA"), "{text:?}");
        }
        assert_eq!(
            found(b"\xff\n; filament_type = P\xffA\n").as_deref(),
            Some(" P\u{fffd}A")
        );
        for text in [
            "G28 ; filament_type = PLA",
            " ; filament_type = PLA",
            ";; filament_type = PLA",
            "; filament_type",
            "",
        ] {
            assert_eq!(found(text.as_bytes()), None, "{text:?}");
        }
    }

    #[test]
    fn a_walk_leaves_out_pictures_and_links_to_folders() {
        let root = test_data();
        let gcodes = root.join("gcodes");
        std::fs::create_dir_all(gcodes.join(".thumbs/a.gcode")).unwrap();
        std::fs::create_dir_all(gcodes.join("b.gcode")).unwrap();
        std::fs::write(gcodes.join(".thumbs/a.gcode/plate_1.png"), "").unwrap();
        std::fs::write(gcodes.join("a.gcode.3mf"), "").unwrap();
        std::fs::write(gcodes.join("b.gcode/c.gcode"), "").unwrap();
        std::os::unix::fs::symlink(gcodes.join("b.gcode"), gcodes.join("linked")).unwrap();
        std::os::unix::fs::symlink(gcodes.join("b.gcode/c.gcode"), gcodes.join("d.gcode")).unwrap();
        let mut found = Vec::new();
        walk(&gcodes, &mut found);
        let mut names: Vec<_> = found
            .iter()
            .map(|(path, _)| Path::new(path).strip_prefix(&gcodes).unwrap())
            .collect();
        names.sort();
        assert_eq!(
            names,
            [
                Path::new("a.gcode.3mf"),
                Path::new("b.gcode/c.gcode"),
                Path::new("d.gcode")
            ]
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn an_archive_opens_with_and_without_a_comment() {
        let root = test_data();
        // An empty archive: only the end record.
        let mut bytes = b"PK\x05\x06".to_vec();
        bytes.resize(22, 0);
        let path = root.join("a.zip");
        let open = |bytes: &[u8]| {
            std::fs::write(&path, bytes).unwrap();
            zip::Archive::open(&path).map(|archive| archive.members.len())
        };
        assert_eq!(open(&bytes), Ok(0));
        bytes[20] = 5;
        bytes.extend_from_slice(b"hello");
        assert_eq!(open(&bytes), Ok(0));
        for not_one in [&b""[..], b"PK", b"twenty-two bytes, or so", &[b'x'; 70000]] {
            assert_eq!(open(not_one), Err("File is not a zip file".to_string()));
        }
        std::fs::remove_dir_all(root).unwrap();
    }
}
