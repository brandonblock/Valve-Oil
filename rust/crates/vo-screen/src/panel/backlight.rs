//! The panel's backlight (`/sys/class/backlight/backlight`). QIDI's app leaves it at 0 when it put the panel to
//! sleep, so the VO screen sets it as it starts. The level is VO UI's `vo_screen.brightness`, 50 to 100 percent.

use std::path::Path;

pub const DEVICE: &str = "/sys/class/backlight/backlight";
/// The lowest brightness the VO screen sets, in percent.
pub const MIN_PERCENT: f64 = 50.0;

/// A stored brightness clamped to what the VO screen allows; 100 when there is none.
pub fn percent(stored: Option<f64>) -> f64 {
    stored.filter(|v| v.is_finite()).unwrap_or(100.0).clamp(MIN_PERCENT, 100.0)
}

/// Sets the backlight at `dir`, a printer path such as [`DEVICE`], to `percent` of its maximum, or off at 0. Err when it can't (no
/// backlight, or no permission to write it).
pub fn set(dir: &Path, percent: f64) -> Result<u32, String> {
    let dir = &vo_common::paths::host(&dir.to_string_lossy());
    let max: u32 = std::fs::read_to_string(dir.join("max_brightness"))
        .map_err(|e| e.to_string())?
        .trim()
        .parse()
        .map_err(|_| "unreadable max_brightness".to_string())?;
    // 0 is off, for the Off screensaver; any other level is at least 1, so the panel stays lit.
    let level = if percent <= 0.0 { 0 } else { ((max as f64 * percent / 100.0).round() as u32).clamp(1, max.max(1)) };
    std::fs::write(dir.join("brightness"), level.to_string()).map_err(|e| e.to_string())?;
    Ok(level)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clamps_and_writes() {
        assert_eq!(percent(None), 100.0);
        assert_eq!(percent(Some(10.0)), 50.0);
        assert_eq!(percent(Some(75.0)), 75.0);
        assert_eq!(percent(Some(f64::NAN)), 100.0);
        let dir = std::env::temp_dir().join(format!("vo-backlight-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("max_brightness"), "255\n").unwrap();
        assert_eq!(set(&dir, 50.0), Ok(128));
        assert_eq!(std::fs::read_to_string(dir.join("brightness")).unwrap(), "128");
        // The Off screensaver turns it off.
        assert_eq!(set(&dir, 0.0), Ok(0));
        assert_eq!(std::fs::read_to_string(dir.join("brightness")).unwrap(), "0");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
