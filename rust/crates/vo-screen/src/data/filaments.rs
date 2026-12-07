//! Setting what a Box slot holds, as VO UI's filament dialog does (`components/box/FilamentDialog.tsx` and
//! `FilamentPicker.tsx`): QIDI's filament database on firmware 01.01.07.01 (`qidi_filament_config/filament-0.4.json`)
//! or its numbered list before it (`officiall_filas_list.cfg`), the choices each offers, VO UI's color palette, and
//! the `SAVE_VARIABLE` lines Save sends.

use super::qbox::{FilamentList, Slot};
use crate::gfx::color::Color;
use serde::de::{Deserializer, IgnoredAny, MapAccess, Visitor};
use std::fmt;

/// The database file under Moonraker's `config` root.
pub const DATABASE_PATH: &str = "qidi_filament_config/filament-0.4.json";
/// QIDI's list under the `config` root.
pub const LEGACY_LIST_PATH: &str = "officiall_filas_list.cfg";

/// An entry of the firmware filament database, keyed by its QF filament ID.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Filament {
    pub id: String,
    pub name: String,
    pub kind: String,
    pub vendor: String,
}

/// `parseQidiFilamentDatabase`, reading only the fields it keeps: the file carries every slicer setting of each
/// filament, which would cost the screen memory it doesn't have to hold as a whole.
pub fn parse_database(text: &str) -> Option<Vec<Filament>> {
    let mut de = serde_json::Deserializer::from_str(text);
    let list = (&mut de).deserialize_map(Entries).ok()?;
    de.end().ok()?;
    Some(list)
}

struct Entries;

impl<'de> Visitor<'de> for Entries {
    type Value = Vec<Filament>;

    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("an object of filaments")
    }

    fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Vec<Filament>, M::Error> {
        let mut out = Vec::new();
        while let Some(name) = map.next_key::<String>()? {
            let entry: Entry = map.next_value()?;
            if let Some(id) = entry.id.filter(|id| valid_id(id)) {
                out.push(Filament {
                    id,
                    name,
                    kind: entry.kind.unwrap_or_default(),
                    vendor: entry.vendor.unwrap_or_default(),
                });
            }
        }
        Ok(out)
    }
}

/// QF IDs: capitals then digits (`/^[A-Z]+\d+$/`).
fn valid_id(id: &str) -> bool {
    let letters = id.bytes().take_while(u8::is_ascii_uppercase).count();
    letters > 0 && letters < id.len() && id.bytes().skip(letters).all(|b| b.is_ascii_digit())
}

#[derive(Default)]
struct Entry {
    id: Option<String>,
    kind: Option<String>,
    vendor: Option<String>,
}

impl<'de> serde::Deserialize<'de> for Entry {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Entry, D::Error> {
        d.deserialize_any(EntryVisitor)
    }
}

struct EntryVisitor;

/// A string field as `String(value)`; anything else is kept only when it is text.
fn text_of(v: serde_json::Value) -> Option<String> {
    match v {
        serde_json::Value::String(s) => Some(s),
        serde_json::Value::Number(n) => Some(n.to_string()),
        serde_json::Value::Bool(b) => Some(b.to_string()),
        _ => None,
    }
}

impl<'de> Visitor<'de> for EntryVisitor {
    type Value = Entry;

    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("a filament")
    }

    fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Entry, M::Error> {
        let mut e = Entry::default();
        while let Some(key) = map.next_key::<String>()? {
            match key.as_str() {
                // Only a string ID counts (`typeof entry.filament_id === 'string'`).
                "filament_id" => {
                    e.id = match map.next_value::<serde_json::Value>()? {
                        serde_json::Value::String(s) => Some(s),
                        _ => None,
                    }
                }
                "type" => e.kind = text_of(map.next_value()?),
                "filament_vendor" => e.vendor = text_of(map.next_value()?),
                _ => {
                    map.next_value::<IgnoredAny>()?;
                }
            }
        }
        Ok(e)
    }

    // Anything that isn't an object has no filament.
    fn visit_unit<E>(self) -> Result<Entry, E> {
        Ok(Entry::default())
    }
    fn visit_bool<E>(self, _: bool) -> Result<Entry, E> {
        Ok(Entry::default())
    }
    fn visit_i64<E>(self, _: i64) -> Result<Entry, E> {
        Ok(Entry::default())
    }
    fn visit_u64<E>(self, _: u64) -> Result<Entry, E> {
        Ok(Entry::default())
    }
    fn visit_f64<E>(self, _: f64) -> Result<Entry, E> {
        Ok(Entry::default())
    }
    fn visit_str<E>(self, _: &str) -> Result<Entry, E> {
        Ok(Entry::default())
    }
    fn visit_seq<S: serde::de::SeqAccess<'de>>(self, mut seq: S) -> Result<Entry, S::Error> {
        while seq.next_element::<IgnoredAny>()?.is_some() {}
        Ok(Entry::default())
    }
}

/// VO UI's `FILAMENT_PALETTE`: 43 common filament colors as a rainbow, the pastels, earth tones, then white to black.
pub const PALETTE: [u32; 43] = [
    0x8B1E2B, 0xE5484D, 0xFF6F61, 0xFF7A1A, 0xB87333, 0x8B5A3C, 0xD4A82A, 0xF5C542, 0xC7D93A, 0x556B2F, 0x39FF14,
    0x30A46C, 0x1E7F5C, 0x2EC4B6, 0x0E4D64, 0x4CC9F0, 0x2F6BFF, 0x2E3A8C, 0x7B5CE5, 0xB24BD6, 0xE5007E, 0xE46FA8,
    0xF2A1A1, 0xFFD6A5, 0xFFF3B0, 0xCDEAC0, 0xA0E7D0, 0xBDE0FE, 0xA2B9FF, 0xC9B6FF, 0xE7C6FF, 0xFFC8DD, 0xF4E9D0,
    0xE8D9B5, 0xC9A27A, 0x4A2F1F, 0xFFFFFF, 0xF2EFE8, 0xC8CCD2, 0x8A8F98, 0x5A6068, 0x33373D, 0x000000,
];

/// `byCount`: the most common values first, then the rest alphabetically.
pub fn by_count<'a>(values: impl Iterator<Item = &'a str>) -> Vec<String> {
    let mut counts: Vec<(String, usize)> = Vec::new();
    for v in values.filter(|v| !v.is_empty()) {
        match counts.iter_mut().find(|(k, _)| k == v) {
            Some((_, n)) => *n += 1,
            None => counts.push((v.to_string(), 1)),
        }
    }
    counts.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| locale_cmp(&a.0, &b.0)));
    counts.into_iter().map(|(v, _)| v).collect()
}

/// `localeCompare` closely enough for filament names: case-insensitive first, then by case.
fn locale_cmp(a: &str, b: &str) -> std::cmp::Ordering {
    a.to_lowercase().cmp(&b.to_lowercase()).then_with(|| a.cmp(b))
}

/// The materials the database offers, by count.
pub fn materials(db: &[Filament]) -> Vec<String> {
    by_count(db.iter().map(|f| f.kind.as_str()))
}

/// The brands making a material, QIDI first as the touchscreen lists them, then by count.
pub fn brands(db: &[Filament], material: &str) -> Vec<String> {
    let all = by_count(db.iter().filter(|f| f.kind == material).map(|f| f.vendor.as_str()));
    if all.iter().any(|v| v == "QIDI") {
        std::iter::once("QIDI".to_string()).chain(all.into_iter().filter(|v| v != "QIDI")).collect()
    } else {
        all
    }
}

/// The filaments a brand makes of a material; offered as a choice only when there are several.
pub fn filaments<'a>(db: &'a [Filament], material: &str, brand: Option<&str>) -> Vec<&'a Filament> {
    db.iter().filter(|f| f.kind == material && Some(f.vendor.as_str()) == brand).collect()
}

/// `pickType`: the filament a material choice lands on, keeping the brand when it makes that material, else QIDI's,
/// else Generic's, else the first.
pub fn pick_material<'a>(db: &'a [Filament], material: &str, brand: Option<&str>) -> Option<&'a Filament> {
    let same: Vec<&Filament> = db.iter().filter(|f| f.kind == material).collect();
    same.iter()
        .find(|f| Some(f.vendor.as_str()) == brand)
        .or_else(|| same.iter().find(|f| f.vendor == "QIDI"))
        .or_else(|| same.iter().find(|f| f.vendor == "Generic"))
        .or_else(|| same.first())
        .copied()
}

/// `pickVendor`: the brand's first filament of the material.
pub fn pick_brand<'a>(db: &'a [Filament], material: &str, brand: &str) -> Option<&'a Filament> {
    db.iter().find(|f| f.kind == material && f.vendor == brand)
}

/// `shortName`: a filament's name without its brand in front.
pub fn short_name(f: &Filament) -> &str {
    if !f.vendor.is_empty() {
        if let Some(rest) = f.name.strip_prefix(f.vendor.as_str()).and_then(|r| r.strip_prefix(' ')) {
            return rest;
        }
    }
    &f.name
}

/// Earlier firmware's numbered filaments (`[filaN]` with a `filament` name), as (ID, name), in the list's order.
pub fn legacy_filaments(list: &FilamentList) -> Vec<(String, String)> {
    let mut out: Vec<(u64, String, String)> = list
        .iter()
        .filter_map(|(key, entry)| {
            let id = key.strip_prefix("fila")?;
            let n: u64 = id.parse().ok().filter(|_| id.bytes().all(|b| b.is_ascii_digit()))?;
            let name = entry.get("filament").filter(|s| !s.is_empty())?;
            Some((n, id.to_string(), name.clone()))
        })
        .collect();
    // The file lists them in order; a map loses that, so they're put back in numeric order.
    out.sort_by_key(|(n, _, _)| *n);
    out.into_iter().map(|(_, id, name)| (id, name)).collect()
}

/// Earlier firmware's vendors (`[vendor_list]`), as (ID, name) in numeric order.
pub fn legacy_vendors(list: &FilamentList) -> Vec<(String, String)> {
    let mut out: Vec<(String, String)> =
        list.get("vendor_list").map(|v| v.iter().map(|(k, n)| (k.clone(), n.clone())).collect()).unwrap_or_default();
    out.sort_by(|a, b| match (a.0.parse::<u64>(), b.0.parse::<u64>()) {
        (Ok(x), Ok(y)) => x.cmp(&y),
        _ => a.0.cmp(&b.0),
    });
    out
}

/// Earlier firmware's colors (`[colordict]`) as (color, ID), in numeric ID order: the palette there.
pub fn legacy_colors(list: &FilamentList) -> Vec<(Color, String)> {
    let mut ids: Vec<(String, String)> =
        list.get("colordict").map(|d| d.iter().map(|(k, v)| (k.clone(), v.clone())).collect()).unwrap_or_default();
    ids.sort_by(|a, b| match (a.0.parse::<u64>(), b.0.parse::<u64>()) {
        (Ok(x), Ok(y)) => x.cmp(&y),
        _ => a.0.cmp(&b.0),
    });
    let mut out: Vec<(Color, String)> = Vec::new();
    for (id, value) in ids {
        if let Some(c) = super::qbox::color(&serde_json::Value::String(value)) {
            // `colorIds` keys by color: a later ID for the same color wins, in the first one's place.
            match out.iter_mut().find(|(k, _)| *k == c) {
                Some(entry) => entry.1 = id,
                None => out.push((c, id)),
            }
        }
    }
    out
}

/// The color as QIDI saves it: six hex digits, upper case.
pub fn hex6(c: Color) -> String {
    format!("{:02X}{:02X}{:02X}", c.r, c.g, c.b)
}

/// What the dialog has picked: a filament ID, a vendor ID (earlier firmware), and a color.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Picked {
    pub filament: Option<String>,
    pub vendor: Option<String>,
    pub color: Option<Color>,
}

/// The lines Save sends for `slot` (FilamentDialog's `save`), joined into one script, or None when nothing changed.
/// With the database: the QF ID quoted twice and the color as a one-element list. Earlier firmware: numeric
/// filament, vendor, and color IDs.
pub fn save_script(
    slot: &Slot,
    picked: &Picked,
    database: bool,
    saved_vendor: Option<&str>,
    legacy_colors: &[(Color, String)],
) -> Option<String> {
    let filament = picked.filament.as_deref()?;
    let i = slot.index;
    let mut lines = Vec::new();
    let color_changed = picked.color.is_some() && picked.color != slot.color;
    if database {
        if Some(filament) != slot.filament_id.as_deref() {
            lines.push(format!("SAVE_VARIABLE VARIABLE=filament_slot{i} VALUE='\"{filament}\"'"));
        }
        if let (true, Some(c)) = (color_changed, picked.color) {
            lines.push(format!("SAVE_VARIABLE VARIABLE=color_slot{i} VALUE=\"['{}']\"", hex6(c)));
        }
    } else {
        let color_id = picked.color.and_then(|c| legacy_colors.iter().find(|(k, _)| *k == c).map(|(_, id)| id));
        if Some(filament) != slot.filament_id.as_deref() {
            lines.push(format!("SAVE_VARIABLE VARIABLE=filament_slot{i} VALUE={filament}"));
        }
        if let Some(v) = picked.vendor.as_deref().filter(|v| Some(*v) != saved_vendor) {
            lines.push(format!("SAVE_VARIABLE VARIABLE=vendor_slot{i} VALUE={v}"));
        }
        if let (Some(id), true) = (color_id, color_changed) {
            lines.push(format!("SAVE_VARIABLE VARIABLE=color_slot{i} VALUE={id}"));
        }
    }
    (!lines.is_empty()).then(|| lines.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::qbox::parse_filament_list;

    fn db() -> Vec<Filament> {
        parse_database(
            r#"{
              "QIDI PLA Basic": {"filament_id": "QFA01", "type": "PLA", "filament_vendor": "QIDI", "nozzle_temperature": [190, 230]},
              "QIDI PLA Matte": {"filament_id": "QFA02", "type": "PLA", "filament_vendor": "QIDI", "other": {"deep": [1, {"x": null}]}},
              "QIDI PETG Tough": {"filament_id": "QFB01", "type": "PETG", "filament_vendor": "QIDI"},
              "Polymaker PETG": {"filament_id": "QFB12", "type": "PETG", "filament_vendor": "Polymaker"},
              "Bambu PLA": {"filament_id": "QFA30", "type": "PLA", "filament_vendor": "Bambu"},
              "Generic TPU 95A": {"filament_id": "QFD01", "type": "TPU", "filament_vendor": "Generic"},
              "Bad": {"filament_id": 12, "type": "PLA"},
              "Lower": {"filament_id": "qf1", "type": "PLA"},
              "version": "1.0"
            }"#,
        )
        .unwrap()
    }

    #[test]
    fn database_keeps_valid_ids_only() {
        let d = db();
        assert_eq!(d.len(), 6);
        assert_eq!(
            d[1],
            Filament { id: "QFA02".into(), name: "QIDI PLA Matte".into(), kind: "PLA".into(), vendor: "QIDI".into() }
        );
        assert!(parse_database("[1, 2]").is_none());
    }

    #[test]
    fn choices_as_vo_ui_orders_them() {
        let d = db();
        assert_eq!(materials(&d), vec!["PLA", "PETG", "TPU"]);
        assert_eq!(brands(&d, "PLA"), vec!["QIDI", "Bambu"]);
        assert_eq!(brands(&d, "PETG"), vec!["QIDI", "Polymaker"]);
        assert_eq!(filaments(&d, "PLA", Some("QIDI")).len(), 2);
        // Changing the material keeps the brand when it makes it, else QIDI, else Generic.
        assert_eq!(pick_material(&d, "PETG", Some("Polymaker")).unwrap().id, "QFB12");
        assert_eq!(pick_material(&d, "PETG", Some("Bambu")).unwrap().id, "QFB01");
        assert_eq!(pick_material(&d, "TPU", Some("QIDI")).unwrap().id, "QFD01");
        assert_eq!(pick_brand(&d, "PLA", "Bambu").unwrap().id, "QFA30");
        assert_eq!(short_name(&d[1]), "PLA Matte");
    }

    fn slot() -> Slot {
        Slot {
            index: 1,
            label: "1B".into(),
            present: true,
            name: None,
            kind: None,
            vendor: None,
            color: Some(Color::hex(0xf2f2f2)),
            filament_id: Some("QFA01".into()),
            min_temp: None,
            max_temp: None,
            box_max_temp: None,
            reading: false,
        }
    }

    #[test]
    fn save_writes_what_vo_ui_writes() {
        let s = slot();
        let picked = Picked { filament: Some("QFA02".into()), vendor: None, color: Some(Color::hex(0xe5484d)) };
        assert_eq!(
            save_script(&s, &picked, true, None, &[]).unwrap(),
            "SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='\"QFA02\"'\nSAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['E5484D']\""
        );
        let same = Picked { filament: Some("QFA01".into()), vendor: None, color: s.color };
        assert_eq!(save_script(&s, &same, true, None, &[]), None);
        assert_eq!(save_script(&s, &Picked::default(), true, None, &[]), None);

        let list = parse_filament_list(
            "[fila2]\nfilament = PLA Matte\n[colordict]\n1 = #FFFFFF\n5 = #E5484D\n[vendor_list]\n1 = QIDI\n",
        );
        let colors = legacy_colors(&list);
        let mut old = slot();
        old.filament_id = Some("1".into());
        let picked = Picked { filament: Some("2".into()), vendor: Some("1".into()), color: Some(Color::hex(0xe5484d)) };
        assert_eq!(
            save_script(&old, &picked, false, Some("0"), &colors).unwrap(),
            "SAVE_VARIABLE VARIABLE=filament_slot1 VALUE=2\nSAVE_VARIABLE VARIABLE=vendor_slot1 VALUE=1\nSAVE_VARIABLE VARIABLE=color_slot1 VALUE=5"
        );
        assert_eq!(legacy_filaments(&list), vec![("2".to_string(), "PLA Matte".to_string())]);
        assert_eq!(legacy_vendors(&list), vec![("1".to_string(), "QIDI".to_string())]);
    }

    #[test]
    fn palette_is_vo_uis() {
        assert_eq!(PALETTE.len(), 43);
        assert_eq!(hex6(Color::hex(PALETTE[0])), "8B1E2B");
    }
}
