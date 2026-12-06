//! The G-code files the Files screen and the print setup show, as VO UI's file browser and print dialog read them
//! (`ui/src/state/files.ts`, `components/files/fs.ts`, `components/FileCard.tsx`, `qidi/qidi-box.ts`): one folder of
//! the gcodes root at a time, each file's slicer metadata asked for only while it's on the screen, its last result
//! from print history, and its thumbnail decoded at the size it's drawn and dropped when it leaves the screen.

use super::job::FileMeta;
use super::qbox::{Slot, EXTERNAL_SLOT};
use crate::gfx::color::{Color, Theme};
use crate::gfx::image::{image_id, Image};
use serde_json::Value;
use std::cmp::Ordering;
use std::collections::{BTreeMap, HashMap};
use std::path::Path;
use std::rc::Rc;

/// The extensions VO UI prints (`GCODE_EXTENSIONS`).
const PRINTABLE: [&str; 7] = [".gcode", ".g", ".gc", ".gco", ".ufp", ".nc", ".3mf"];
/// Larger thumbnails are refused rather than decoded.
const MAX_SIDE: u32 = 1024;
const MAX_FILE: u64 = 4 * 1024 * 1024;
/// Print history read for each file's result, newest first, as VO UI's file browser reads it.
pub const HISTORY_JOBS: usize = 500;
/// History is read this many jobs at a time, so one answer never holds hundreds of jobs' metadata at once.
pub const HISTORY_PAGE: usize = 50;

/// A file or folder in a listing.
#[derive(Clone, Debug, PartialEq)]
pub struct Entry {
    pub name: String,
    /// Relative to the gcodes root.
    pub path: String,
    /// Seconds since the epoch.
    pub modified: f64,
}

/// One folder of the gcodes root.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Listing {
    /// The folder, relative to the gcodes root ("" for the root).
    pub path: String,
    pub dirs: Vec<Entry>,
    pub files: Vec<Entry>,
}

/// The Files screen's orders: VO UI's default (modified, newest first), by name, and by the slicer's time.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default, Hash)]
pub enum Sort {
    #[default]
    Newest,
    Name,
    Time,
}

impl Sort {
    pub const ALL: [Sort; 3] = [Sort::Newest, Sort::Name, Sort::Time];

    pub fn label(self) -> &'static str {
        match self {
            Sort::Newest => "Newest",
            Sort::Name => "Name",
            Sort::Time => "Print time",
        }
    }
}

/// A print in history, as much of it as the file results need.
#[derive(Clone, Debug, PartialEq)]
pub struct PastPrint {
    pub job_id: String,
    pub filename: String,
    pub start_time: f64,
    pub status: String,
}

impl PastPrint {
    pub fn parse(job: &Value) -> Option<PastPrint> {
        Some(PastPrint {
            job_id: job.get("job_id").and_then(Value::as_str).unwrap_or("").to_string(),
            filename: job.get("filename")?.as_str()?.to_string(),
            start_time: job.get("start_time").and_then(Value::as_f64).unwrap_or(0.0),
            status: job.get("status").and_then(Value::as_str).unwrap_or("").to_string(),
        })
    }
}

/// A file's last result, as VO UI's `outcomeLabel` words it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    New,
    Printed(usize),
    Printing,
    Cancelled,
    Failed,
}

impl Outcome {
    pub fn label(self) -> String {
        match self {
            Outcome::New => "New".into(),
            Outcome::Printed(n) if n > 1 => format!("Printed {n}×"),
            Outcome::Printed(_) => "Printed".into(),
            Outcome::Printing => "Printing".into(),
            Outcome::Cancelled => "Cancelled".into(),
            Outcome::Failed => "Failed".into(),
        }
    }
}

/// `fileHistory`: the file's newest job and its completed prints, counting only jobs that started after the file was
/// last changed (an earlier job of that name printed a file since replaced).
pub fn outcome(history: &[PastPrint], path: &str, modified: f64) -> Outcome {
    let mut own = history.iter().filter(|j| j.filename == path && j.start_time >= modified);
    let Some(last) = own.next() else { return Outcome::New };
    let completed = (last.status == "completed") as usize + own.filter(|j| j.status == "completed").count();
    match last.status.as_str() {
        "completed" => Outcome::Printed(completed),
        "cancelled" => Outcome::Cancelled,
        "in_progress" => Outcome::Printing,
        _ => Outcome::Failed,
    }
}

/// What the Files screen and the print setup hold while they're shown; dropped when the operator leaves them.
#[derive(Default)]
pub struct Files {
    pub listing: Option<Listing>,
    /// Why the folder couldn't be read.
    pub error: Option<String>,
    /// The files of the listing in the chosen order (indexes into `listing.files`).
    pub order: Vec<usize>,
    /// The order `order` was sorted in.
    pub sorted_by: Option<Sort>,
    /// Newest first.
    pub history: Vec<PastPrint>,
    /// Metadata by file path; None where Moonraker has none for the file.
    pub meta: HashMap<String, Option<FileMeta>>,
    /// Thumbnails by file path and the size they were decoded at.
    pub thumbs: HashMap<(String, u32), Rc<Image>>,
    /// The bed mesh profiles Klipper has saved, once read.
    pub profiles: Option<Vec<String>>,
}

impl Files {
    pub fn meta(&self, path: &str) -> Option<&FileMeta> {
        self.meta.get(path).and_then(Option::as_ref)
    }

    pub fn thumb(&self, path: &str, size: u32) -> Option<&Rc<Image>> {
        self.thumbs.get(&(path.to_string(), size))
    }

    /// Sorts the listing's files; folders keep their name order (VO UI lists folders first).
    pub fn sort(&mut self, by: Sort) {
        let Some(listing) = &self.listing else {
            self.order.clear();
            return;
        };
        let mut order: Vec<usize> = (0..listing.files.len()).collect();
        let files = &listing.files;
        let time = |i: usize| self.meta(&files[i].path).and_then(|m| m.estimated_time);
        order.sort_by(|&a, &b| {
            let (ea, eb) = (&files[a], &files[b]);
            let by_value = match by {
                Sort::Newest => eb.modified.partial_cmp(&ea.modified).unwrap_or(Ordering::Equal),
                Sort::Name => Ordering::Equal,
                // Shortest first, files without a time last.
                Sort::Time => match (time(a), time(b)) {
                    (Some(x), Some(y)) => x.partial_cmp(&y).unwrap_or(Ordering::Equal),
                    (Some(_), None) => Ordering::Less,
                    (None, Some(_)) => Ordering::Greater,
                    (None, None) => Ordering::Equal,
                },
            };
            by_value.then_with(|| natural_cmp(&ea.name, &eb.name))
        });
        self.order = order;
        self.sorted_by = Some(by);
    }
}

/// Reads `server.files.get_directory`'s answer for `path`: printable files and folders, without the ones VO UI always
/// hides, hidden ones (a leading dot), or ones nothing on the screen prints.
pub fn parse_listing(path: &str, v: &Value) -> Listing {
    let join = |name: &str| if path.is_empty() { name.to_string() } else { format!("{path}/{name}") };
    let entries = |key: &str, name_key: &str, keep: &dyn Fn(&str) -> bool| -> Vec<Entry> {
        v.get(key)
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(|e| {
                let name = e.get(name_key)?.as_str()?;
                keep(name).then(|| Entry {
                    name: name.to_string(),
                    path: join(name),
                    modified: e.get("modified").and_then(Value::as_f64).unwrap_or(0.0),
                })
            })
            .collect()
    };
    let mut dirs = entries("dirs", "dirname", &|n| !n.starts_with('.'));
    dirs.sort_by(|a, b| natural_cmp(&a.name, &b.name));
    let files = entries("files", "filename", &|n| {
        !n.starts_with('.') && !n.starts_with("thumbs") && !n.ends_with(".ignoreme") && is_printable(n)
    });
    Listing { path: path.to_string(), dirs, files }
}

/// `isPrintable`.
pub fn is_printable(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    match lower.rfind('.') {
        Some(i) if i > 0 => PRINTABLE.contains(&&lower[i..]),
        _ => false,
    }
}

/// Names in the order VO UI's collator sorts them: letters without case, runs of digits by their value.
pub fn natural_cmp(a: &str, b: &str) -> Ordering {
    let (mut x, mut y) = (a.chars().peekable(), b.chars().peekable());
    loop {
        match (x.peek().copied(), y.peek().copied()) {
            (None, None) => return Ordering::Equal,
            (None, Some(_)) => return Ordering::Less,
            (Some(_), None) => return Ordering::Greater,
            (Some(c), Some(d)) if c.is_ascii_digit() && d.is_ascii_digit() => {
                let mut na = String::new();
                while let Some(c) = x.peek().copied().filter(char::is_ascii_digit) {
                    na.push(c);
                    x.next();
                }
                let mut nb = String::new();
                while let Some(d) = y.peek().copied().filter(char::is_ascii_digit) {
                    nb.push(d);
                    y.next();
                }
                let (ta, tb) = (na.trim_start_matches('0'), nb.trim_start_matches('0'));
                let o = ta.len().cmp(&tb.len()).then_with(|| ta.cmp(tb));
                if o != Ordering::Equal {
                    return o;
                }
            }
            (Some(c), Some(d)) => {
                let o = c.to_lowercase().cmp(d.to_lowercase());
                if o != Ordering::Equal {
                    return o;
                }
                x.next();
                y.next();
            }
        }
    }
}

/// The filament types a file uses, once each, as VO UI's file card lists them: "PLA", or "PLA +1" for more.
pub fn filament_summary(meta: &FileMeta) -> Option<String> {
    let mut types: Vec<&str> = Vec::new();
    for t in meta.filament_types.iter().map(|t| t.trim()).filter(|t| !t.is_empty()) {
        if !types.contains(&t) {
            types.push(t);
        }
    }
    match types.len() {
        0 => None,
        1 => Some(types[0].to_string()),
        n => Some(format!("{} +{}", types[0], n - 1)),
    }
}

/// A tool a file prints with, its filament's type and color from the slicer.
#[derive(Clone, Debug, PartialEq)]
pub struct FileTool {
    pub tool: u32,
    pub kind: String,
    pub color: Option<Color>,
}

/// `qidiBoxFileTools`: the tools the file names, or, when it names none, every filament of its slicer project (T0
/// when there are none), and whether the file named them.
pub fn file_tools(meta: &FileMeta) -> (Vec<FileTool>, bool) {
    let named = !meta.tools.is_empty();
    let tools: Vec<u32> = if named {
        meta.tools.clone()
    } else {
        (0..meta.filament_colors.len().max(meta.filament_types.len()).max(1) as u32).collect()
    };
    let tools = tools
        .into_iter()
        .map(|tool| FileTool {
            tool,
            kind: meta.filament_types.get(tool as usize).cloned().unwrap_or_default(),
            color: meta.filament_colors.get(tool as usize).and_then(|c| super::qbox::color(&Value::String(c.clone()))),
        })
        .collect();
    (tools, named)
}

/// `qidiBoxSlotsForTool`: loaded Box slots holding the tool's filament type.
pub fn slots_for_tool<'a>(tool: &FileTool, slots: &'a [Slot]) -> Vec<&'a Slot> {
    slots
        .iter()
        .filter(|s| {
            s.index != EXTERNAL_SLOT
                && s.present
                && s.kind.as_deref().is_some_and(|k| k.to_uppercase() == tool.kind.trim().to_uppercase())
        })
        .collect()
}

/// The squared distance between two colors, unknown ones farthest (`colorDistance`).
fn color_distance(a: Option<Color>, b: Option<Color>) -> i64 {
    match (a, b) {
        (Some(a), Some(b)) => {
            let d = |x: u8, y: u8| (x as i64 - y as i64).pow(2);
            d(a.r, b.r) + d(a.g, b.g) + d(a.b, b.b)
        }
        _ => i64::MAX,
    }
}

/// `matchQidiBoxSlots`: each tool in order gets the unused slot of its type nearest its color; a tool left without
/// one stays unmatched.
pub fn match_slots(tools: &[FileTool], slots: &[Slot]) -> BTreeMap<u32, usize> {
    let mut used: Vec<usize> = Vec::new();
    let mut out = BTreeMap::new();
    for tool in tools {
        let mut options: Vec<&Slot> =
            slots_for_tool(tool, slots).into_iter().filter(|s| !used.contains(&s.index)).collect();
        // A stable sort keeps slot order between equally near colors, as VO UI's does.
        options.sort_by_key(|s| color_distance(tool.color, s.color));
        if let Some(slot) = options.first() {
            out.insert(tool.tool, slot.index);
            used.push(slot.index);
        }
    }
    out
}

/// A slicer's short name for the print setup: "OrcaSlicer" reads "Orca", "QIDIStudio" reads "QIDI".
pub fn slicer_name(slicer: &str) -> String {
    let s = slicer.trim();
    let lower = s.to_ascii_lowercase();
    for suffix in ["slicer", "studio"] {
        if lower.ends_with(suffix) && lower.len() > suffix.len() {
            return s[..s.len() - suffix.len()].trim_end().to_string();
        }
    }
    s.to_string()
}

/// The bed mesh and polar cooler for one print (`state/print-choice.ts` `PrintChoice`).
#[derive(Clone, Debug, PartialEq, Default)]
pub struct PrintChoice {
    /// A saved mesh's name, or "" for a fresh mesh of the print's area.
    pub mesh: String,
    /// Whether the polar cooler runs, or None where it isn't offered.
    pub polar_cooler: Option<bool>,
}

/// `polarCoolerOffered`: the printer has the cooler's pin and the operator says one is attached.
pub fn polar_cooler_offered(p: &super::printer::Printer) -> bool {
    p.has("output_pin polar_cooler") && truthy(p.variable("vo_polar_cooler_attached"))
}

/// `printChoiceDefaults`: what the print does without a choice. The mesh is `vo_start_bed_mesh_profile`'s; the
/// polar cooler starts on for an OrcaSlicer file (Valve Oil's OrcaSlicer start G-code turns it on), else as QIDI's
/// `enable_polar_cooler` says.
pub fn choice_defaults(p: &super::printer::Printer, slicer: Option<&str>) -> PrintChoice {
    let offered = polar_cooler_offered(p);
    PrintChoice {
        mesh: variable_text(p.variable("vo_start_bed_mesh_profile")),
        polar_cooler: offered.then(|| {
            slicer.is_some_and(|s| s.to_lowercase().contains("orca")) || truthy(p.variable("enable_polar_cooler"))
        }),
    }
}

/// Decodes a thumbnail to fit `size` square (keeping its shape, as `object-contain` does) over the inset color the
/// screens show it on, so drawing it is a copy. An `.svg` is drawn as a PNG would be, for test fixtures.
pub fn decode_thumb(path: &Path, size: u32) -> Option<Image> {
    let meta = std::fs::metadata(path).ok()?;
    if meta.len() > MAX_FILE {
        return None;
    }
    let data = std::fs::read(path).ok()?;
    let id = image_id(&(path, meta.len(), meta.modified().ok(), size));
    let image = if path.extension().is_some_and(|e| e == "svg") {
        let pixmap = crate::gfx::svg::render(std::str::from_utf8(&data).ok()?, size, size)?;
        Image::from_pixmap(&pixmap, id)
    } else {
        let (w, h) = png_size(&data)?;
        let scale = size as f32 / w.max(h) as f32;
        let (fw, fh) = (((w as f32 * scale).round() as usize).max(1), ((h as f32 * scale).round() as usize).max(1));
        Image::from_png_fit(&data, id, fw, fh, MAX_SIDE)?
    };
    Some(image.over(Theme::dark(None).inset))
}

/// A PNG's width and height from its header.
fn png_size(data: &[u8]) -> Option<(u32, u32)> {
    if data.len() < 24 || &data[1..4] != b"PNG" {
        return None;
    }
    let w = u32::from_be_bytes(data[16..20].try_into().ok()?);
    let h = u32::from_be_bytes(data[20..24].try_into().ok()?);
    (w > 0 && h > 0).then_some((w, h))
}

/// The value a saved variable holds as VO UI's `String(value)` writes it ("" for none).
pub fn variable_text(v: &Value) -> String {
    match v {
        Value::Null => String::new(),
        Value::String(s) => s.clone(),
        other => other.to_string(),
    }
}

/// VO UI's `truthy` for saved variables: "1", "true", "yes", "on", or a number above 0.
pub fn truthy(v: &Value) -> bool {
    match v {
        Value::String(s) => ["1", "true", "yes", "on"].contains(&s.trim().to_lowercase().as_str()),
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|n| n > 0.0),
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn listing_keeps_printable_files_and_folders() {
        let l = parse_listing(
            "Calibration",
            &json!({"dirs": [{"dirname": "sub", "modified": 1.0}, {"dirname": ".thumbs", "modified": 1.0}],
                    "files": [{"filename": "a.gcode", "modified": 5.0}, {"filename": "notes.txt", "modified": 1.0},
                              {"filename": ".hidden.gcode", "modified": 1.0}, {"filename": "b.3MF", "modified": 2.0}]}),
        );
        assert_eq!(l.dirs.iter().map(|d| d.path.as_str()).collect::<Vec<_>>(), vec!["Calibration/sub"]);
        assert_eq!(l.files.iter().map(|f| f.name.as_str()).collect::<Vec<_>>(), vec!["a.gcode", "b.3MF"]);
    }

    #[test]
    fn sorts_as_vo_ui() {
        let mut f = Files::default();
        let e = |name: &str, modified: f64| Entry { name: name.into(), path: name.into(), modified };
        f.listing = Some(Listing {
            path: String::new(),
            dirs: vec![],
            files: vec![e("part10.gcode", 3.0), e("Part2.gcode", 1.0), e("part1.gcode", 2.0)],
        });
        f.sort(Sort::Newest);
        assert_eq!(f.order, vec![0, 2, 1]);
        f.sort(Sort::Name);
        assert_eq!(f.order, vec![2, 1, 0]);
        f.meta.insert("part10.gcode".into(), Some(FileMeta { estimated_time: Some(60.0), ..FileMeta::default() }));
        f.meta.insert("Part2.gcode".into(), Some(FileMeta { estimated_time: Some(600.0), ..FileMeta::default() }));
        f.sort(Sort::Time);
        assert_eq!(f.order, vec![0, 1, 2], "shortest first, unknown last");
    }

    #[test]
    fn outcomes_from_history() {
        let job = |name: &str, start: f64, status: &str| PastPrint {
            job_id: String::new(),
            filename: name.into(),
            start_time: start,
            status: status.into(),
        };
        let h = vec![
            job("a.gcode", 30.0, "completed"),
            job("b.gcode", 25.0, "cancelled"),
            job("a.gcode", 20.0, "completed"),
            job("a.gcode", 5.0, "error"),
        ];
        assert_eq!(outcome(&h, "a.gcode", 10.0), Outcome::Printed(2));
        assert_eq!(Outcome::Printed(2).label(), "Printed 2×");
        assert_eq!(outcome(&h, "a.gcode", 25.0), Outcome::Printed(1));
        assert_eq!(outcome(&h, "a.gcode", 40.0), Outcome::New, "replaced since");
        assert_eq!(outcome(&h, "b.gcode", 0.0), Outcome::Cancelled);
        assert_eq!(outcome(&[job("c.gcode", 1.0, "klippy_shutdown")], "c.gcode", 0.0), Outcome::Failed);
    }

    fn slot(index: usize, kind: &str, color: u32, present: bool) -> Slot {
        Slot {
            index,
            label: super::super::qbox::slot_label(index),
            present,
            name: None,
            kind: Some(kind.into()),
            vendor: None,
            color: Some(Color::hex(color)),

            ..Slot::default()
        }
    }

    #[test]
    fn tools_and_matching_follow_vo_ui() {
        let meta = FileMeta::parse(
            "a.gcode",
            &json!({"filament_type": "PLA;PETG;PLA", "filament_colors": ["#F2F2F2", "#F2803A", "#000000"], "used_extruders": [0, 1]}),
        );
        let (tools, named) = file_tools(&meta);
        assert!(named);
        assert_eq!(tools.iter().map(|t| (t.tool, t.kind.as_str())).collect::<Vec<_>>(), vec![(0, "PLA"), (1, "PETG")]);
        let slots = vec![
            slot(0, "PLA", 0x2b2f36, true),
            slot(1, "pla", 0xf2f2f2, true),
            slot(2, "PETG", 0xf2803a, true),
            slot(3, "PLA", 0xffffff, false),
            slot(EXTERNAL_SLOT, "PLA", 0xffffff, true),
        ];
        let m = match_slots(&tools, &slots);
        assert_eq!(m.get(&0), Some(&1), "nearest color of the type");
        assert_eq!(m.get(&1), Some(&2));
        assert_eq!(slots_for_tool(&tools[0], &slots).len(), 2, "loaded Box slots of the type only");
        let (unnamed, named) = file_tools(&FileMeta::parse("b.gcode", &json!({"filament_type": "PLA;PLA"})));
        assert!(!named);
        assert_eq!(unnamed.len(), 2);
        let m = match_slots(&unnamed, &slots);
        assert_eq!((m.get(&0), m.get(&1)), (Some(&0), Some(&1)), "each slot used once, in slot order");
        assert_eq!(file_tools(&FileMeta::default()).0.len(), 1, "T0 when the project lists none");
    }

    #[test]
    fn words() {
        let meta = FileMeta::parse("a.gcode", &json!({"filament_type": "PLA;PETG;PLA"}));
        assert_eq!(filament_summary(&meta).as_deref(), Some("PLA +1"));
        assert_eq!(slicer_name("OrcaSlicer"), "Orca");
        assert_eq!(slicer_name("QIDIStudio"), "QIDI");
        assert_eq!(slicer_name("Cura"), "Cura");
        assert!(truthy(&json!("Yes")) && truthy(&json!(1)) && !truthy(&json!(0)) && !truthy(&Value::Null));
        assert_eq!(variable_text(&json!("default")), "default");
        assert!(is_printable("x.GCODE") && !is_printable("gcode"));
    }
}
