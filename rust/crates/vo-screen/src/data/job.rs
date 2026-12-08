//! The print: its state and progress as VO UI's `state/job.ts` reads them, the file's slicer metadata, and the last
//! finished print from Moonraker's history.

use super::printer::Printer;
use serde_json::Value;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JobState {
    Standby,
    Printing,
    Paused,
    Complete,
    Cancelled,
    Error,
}

impl JobState {
    pub fn parse(s: &str) -> JobState {
        match s {
            "printing" => JobState::Printing,
            "paused" => JobState::Paused,
            "complete" => JobState::Complete,
            "cancelled" => JobState::Cancelled,
            "error" => JobState::Error,
            _ => JobState::Standby,
        }
    }

    pub fn active(self) -> bool {
        matches!(self, JobState::Printing | JobState::Paused)
    }
}

/// `useJob`.
#[derive(Clone, Debug, PartialEq)]
pub struct Job {
    pub state: JobState,
    pub filename: String,
    pub print_duration: f64,
    pub total_duration: f64,
    /// Millimetres of filament used.
    pub filament_used: f64,
    pub current_layer: Option<u32>,
    pub total_layers: Option<u32>,
    pub file_progress: f64,
    pub display_progress: f64,
    pub speed_factor: f64,
    pub extrude_factor: f64,
}

impl Job {
    pub fn read(p: &Printer) -> Job {
        let layer = |field: &str| p.get("print_stats", "info").get(field).and_then(Value::as_u64).map(|v| v as u32);
        Job {
            state: JobState::parse(p.text("print_stats", "state")),
            filename: p.text("print_stats", "filename").to_string(),
            print_duration: p.num("print_stats", "print_duration").unwrap_or(0.0),
            total_duration: p.num("print_stats", "total_duration").unwrap_or(0.0),
            filament_used: p.num("print_stats", "filament_used").unwrap_or(0.0),
            current_layer: layer("current_layer"),
            total_layers: layer("total_layer"),
            file_progress: p.num("virtual_sdcard", "progress").unwrap_or(0.0),
            display_progress: p.num("display_status", "progress").unwrap_or(0.0),
            speed_factor: p.num("gcode_move", "speed_factor").unwrap_or(1.0),
            extrude_factor: p.num("gcode_move", "extrude_factor").unwrap_or(1.0),
        }
    }

    /// `jobProgress`: QIDI's M73 display progress when the slicer sends it, else the file position.
    pub fn progress(&self) -> f64 {
        if self.display_progress > 0.0 {
            self.display_progress
        } else {
            self.file_progress
        }
    }

    /// `remainingSeconds`: the slicer's estimate early on, blended into the file-based extrapolation by progress.
    pub fn remaining(&self, meta: Option<&FileMeta>) -> Option<f64> {
        let p = self.progress();
        let t = self.print_duration;
        let slicer = meta.and_then(|m| m.estimated_time).filter(|e| *e > 0.0).map(|e| (e - t).max(0.0));
        let file = (p > 0.02 && t > 60.0).then(|| t / p - t);
        match (slicer, file) {
            (None, file) => file,
            (slicer, None) => slicer,
            (Some(s), Some(f)) => {
                let w = ((p - 0.05) / 0.45).clamp(0.0, 1.0);
                Some(s * (1.0 - w) + f * w)
            }
        }
    }

    /// How far up the part the print is, 0 to 1: layers when the file reports them, else progress.
    pub fn height_fraction(&self) -> f64 {
        match (self.current_layer, self.total_layers) {
            (Some(c), Some(t)) if t > 0 => (c as f64 / t as f64).clamp(0.0, 1.0),
            _ => self.progress().clamp(0.0, 1.0),
        }
    }
}

/// A thumbnail the slicer put in the file.
#[derive(Clone, Debug, PartialEq)]
pub struct Thumbnail {
    pub width: u32,
    pub height: u32,
    /// Relative to the G-code file's folder.
    pub relative_path: String,
}

/// The slicer metadata Moonraker read from a file (`server.files.metadata`).
#[derive(Clone, Debug, PartialEq, Default)]
pub struct FileMeta {
    pub filename: String,
    pub estimated_time: Option<f64>,
    /// Millimetres.
    pub filament_total: Option<f64>,
    /// Grams.
    pub filament_weight_total: Option<f64>,
    pub layer_height: Option<f64>,
    pub filament_type: Option<String>,
    pub thumbnails: Vec<Thumbnail>,
    /// The slicer that wrote the file ("OrcaSlicer").
    pub slicer: Option<String>,
    /// Each filament's type by its number in the slicer project, empty where unknown (`filament_type` split).
    pub filament_types: Vec<String>,
    /// Each filament's color by its number (`preset_colours`, else `filament_colors`, else `extruder_colors`).
    pub filament_colors: Vec<String>,
    /// The tools the print uses, when the file names them (`used_extruders`, else `referenced_tools`).
    pub tools: Vec<u32>,
}

impl FileMeta {
    pub fn parse(filename: &str, v: &Value) -> FileMeta {
        // QIDI's Moonraker gives some numbers as strings ("layer_height": "0.25").
        let num = |k: &str| {
            let field = v.get(k)?;
            field.as_f64().or_else(|| field.as_str()?.trim().parse().ok()).filter(|n: &f64| n.is_finite() && *n >= 0.0)
        };
        let filament_type = v.get("filament_type").and_then(|t| match t {
            Value::String(s) => Some(s.clone()),
            Value::Array(a) => a.first().and_then(Value::as_str).map(String::from),
            _ => None,
        });
        let thumbnails = v
            .get("thumbnails")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|t| {
                        Some(Thumbnail {
                            width: t.get("width")?.as_u64()? as u32,
                            height: t.get("height")?.as_u64()? as u32,
                            relative_path: t.get("relative_path")?.as_str()?.to_string(),
                        })
                    })
                    .collect()
            })
            .unwrap_or_default();
        let present = |k: &str| v.get(k).filter(|x| !x.is_null());
        let list = |field: &Value| -> Vec<String> {
            match field {
                Value::String(s) => s.split(';').map(|x| x.trim().to_string()).collect(),
                Value::Array(a) => a.iter().map(|x| x.as_str().map_or_else(|| x.to_string(), String::from)).collect(),
                _ => Vec::new(),
            }
        };
        let filament_colors = ["preset_colours", "filament_colors", "extruder_colors"]
            .iter()
            .find_map(|k| present(k))
            .map(list)
            .unwrap_or_default();
        let mut tools: Vec<u32> = Vec::new();
        let listed = present("used_extruders").or_else(|| present("referenced_tools"));
        for t in listed.and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_u64) {
            if !tools.contains(&(t as u32)) {
                tools.push(t as u32);
            }
        }
        FileMeta {
            slicer: v.get("slicer").and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(String::from),
            filament_types: v.get("filament_type").map(list).unwrap_or_default(),
            filament_colors,
            tools,
            filename: filename.to_string(),
            estimated_time: num("estimated_time"),
            filament_total: num("filament_total"),
            filament_weight_total: num("filament_weight_total"),
            layer_height: num("layer_height"),
            // "PLA;PLA" from multi-filament projects reads as its first type.
            filament_type: filament_type
                .map(|t| t.split(';').next().unwrap_or("").trim().to_string())
                .filter(|t| !t.is_empty()),
            thumbnails,
        }
    }

    /// The thumbnail best for drawing `size` pixels square: the smallest at least that big, else the largest.
    pub fn thumbnail_for(&self, size: u32) -> Option<&Thumbnail> {
        let big_enough =
            self.thumbnails.iter().filter(|t| t.width.min(t.height) >= size).min_by_key(|t| t.width * t.height);
        big_enough.or_else(|| self.thumbnails.iter().max_by_key(|t| t.width * t.height))
    }

    /// The thumbnail's path under the G-code folder. Moonraker gives it from the file's folder, except that QIDI's
    /// Moonraker gives a `.3mf`'s from the G-code folder itself (`.thumbs/USB/part.gcode/plate_1.png` for
    /// `USB/part.gcode.3mf`).
    pub fn thumbnail_path(&self, thumb: &Thumbnail) -> String {
        if self.filename.to_ascii_lowercase().ends_with(".3mf") {
            return thumb.relative_path.clone();
        }
        match self.filename.rsplit_once('/') {
            Some((dir, _)) => format!("{dir}/{}", thumb.relative_path),
            None => thumb.relative_path.clone(),
        }
    }
}

/// A print in Moonraker's history.
#[derive(Clone, Debug, PartialEq)]
pub struct PastJob {
    pub filename: String,
    /// Moonraker's status: completed, cancelled, error, klippy_shutdown, interrupted, ...
    pub status: String,
    pub end_time: Option<f64>,
    pub print_duration: f64,
    pub meta: FileMeta,
}

impl PastJob {
    /// The newest job of `server.history.list`.
    pub fn from_history(result: &Value) -> Option<PastJob> {
        let job = result.get("jobs")?.as_array()?.first()?;
        let filename = job.get("filename")?.as_str()?.to_string();
        let meta = job
            .get("metadata")
            .map(|m| FileMeta::parse(&filename, m))
            .unwrap_or_else(|| FileMeta { filename: filename.clone(), ..FileMeta::default() });
        Some(PastJob {
            status: job.get("status").and_then(Value::as_str).unwrap_or("").to_string(),
            end_time: job.get("end_time").and_then(Value::as_f64),
            print_duration: job.get("print_duration").and_then(Value::as_f64).unwrap_or(0.0),
            filename,
            meta,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn remaining_blends_slicer_and_file() {
        let mut p = Printer::default();
        p.merge(&json!({"print_stats": {"state": "printing", "print_duration": 3600.0}, "virtual_sdcard": {"progress": 0.5}}));
        let job = Job::read(&p);
        let meta = FileMeta { estimated_time: Some(8000.0), ..FileMeta::default() };
        // Halfway: the weight is (0.5 - 0.05) / 0.45 = 1, all file-based (3600 left).
        assert!((job.remaining(Some(&meta)).unwrap() - 3600.0).abs() < 1e-6);
        assert!((job.remaining(None).unwrap() - 3600.0).abs() < 1e-6);
        p.merge(&json!({"virtual_sdcard": {"progress": 0.01}, "print_stats": {"print_duration": 30.0}}));
        assert_eq!(Job::read(&p).remaining(Some(&meta)), Some(7970.0));
        p.merge(&json!({"display_status": {"progress": 0.2}}));
        assert_eq!(Job::read(&p).progress(), 0.2);
    }

    #[test]
    fn metadata_and_thumbnails() {
        let meta = FileMeta::parse(
            "parts/stand.gcode",
            &json!({"estimated_time": 9000, "layer_height": "0.25", "filament_type": "PLA;PETG", "thumbnails": [
                {"width": 32, "height": 32, "relative_path": ".thumbs/stand-32x32.png"},
                {"width": 300, "height": 300, "relative_path": ".thumbs/stand-300x300.png"},
                {"width": 160, "height": 160, "relative_path": ".thumbs/stand-160x160.png"}
            ]}),
        );
        assert_eq!(meta.filament_type.as_deref(), Some("PLA"));
        assert_eq!(meta.layer_height, Some(0.25));
        let t = meta.thumbnail_for(150).unwrap();
        assert_eq!(t.width, 160);
        assert_eq!(meta.thumbnail_path(t), "parts/.thumbs/stand-160x160.png");
        assert_eq!(meta.thumbnail_for(500).unwrap().width, 300);
    }

    #[test]
    fn a_3mf_thumbnail_is_under_the_gcode_folder_itself() {
        let meta = FileMeta::parse(
            "USB/part.gcode.3mf",
            &json!({"thumbnails": [{"width": 512, "height": 512, "relative_path": ".thumbs/USB/part.gcode/plate_1.png"}]}),
        );
        assert_eq!(meta.thumbnail_path(&meta.thumbnails[0]), ".thumbs/USB/part.gcode/plate_1.png");
    }

    #[test]
    fn last_job_from_history() {
        let job = PastJob::from_history(&json!({"count": 1, "jobs": [{"filename": "planter_ribbed.gcode", "status": "completed", "end_time": 100.0, "print_duration": 15120.0, "metadata": {"filament_weight_total": 38.2}}]})).unwrap();
        assert_eq!(job.status, "completed");
        assert_eq!(job.meta.filament_weight_total, Some(38.2));
        assert!(PastJob::from_history(&json!({"jobs": []})).is_none());
    }
}
