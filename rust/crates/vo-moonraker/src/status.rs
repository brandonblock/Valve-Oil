//! Printer status as `printer.objects.subscribe` and `notify_status_update` deliver it.

use serde_json::{Map, Value};

/// Merges one object's fields from a subscription's status or a status update into what was known. Klipper sends
/// whole field values, so each field replaces the last, except that QIDI's Klipper sends only what changed inside
/// `multi_color_controller`'s objects, at any depth (`DEEP_COMPARISON_MODULES` in QIDI's `webhooks.py`), so those
/// merge all the way down, as `extra.filament_info` needs.
pub fn merge_fields(object: &str, known: &mut Map<String, Value>, fields: &Map<String, Value>) {
    let deep = object == "multi_color_controller";
    for (k, v) in fields {
        match known.get_mut(k) {
            Some(old) if deep => merge_changes(old, v),
            _ => {
                known.insert(k.clone(), v.clone());
            }
        }
    }
}

/// [`merge_fields`] for fields the caller owns, moved in rather than copied, for a client that merges every status
/// update it receives.
pub fn merge_fields_owned(object: &str, known: &mut Map<String, Value>, fields: Map<String, Value>) {
    let deep = object == "multi_color_controller";
    for (k, v) in fields {
        match known.get_mut(&k) {
            Some(old) if deep => merge_changes_owned(old, v),
            _ => {
                known.insert(k, v);
            }
        }
    }
}

fn merge_changes_owned(old: &mut Value, new: Value) {
    match (old, new) {
        (Value::Object(old), Value::Object(new)) => {
            for (k, v) in new {
                match old.get_mut(&k) {
                    Some(o) => merge_changes_owned(o, v),
                    None => {
                        old.insert(k, v);
                    }
                }
            }
        }
        (old, new) => *old = new,
    }
}

/// Puts what changed into what was there: an object's keys merge, at every depth, and anything else replaces it.
fn merge_changes(old: &mut Value, new: &Value) {
    match (old, new) {
        (Value::Object(old), Value::Object(new)) => {
            for (k, v) in new {
                match old.get_mut(k) {
                    Some(o) => merge_changes(o, v),
                    None => {
                        old.insert(k.clone(), v.clone());
                    }
                }
            }
        }
        (old, new) => *old = new.clone(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn merged(object: &str, updates: &[Value]) -> Value {
        let mut known = Map::new();
        let mut owned = Map::new();
        for u in updates {
            merge_fields(object, &mut known, u.as_object().unwrap());
            merge_fields_owned(object, &mut owned, u.as_object().unwrap().clone());
        }
        assert_eq!(
            known, owned,
            "merging owned fields gives what merging borrowed ones gives"
        );
        Value::Object(known)
    }

    #[test]
    fn box_controller_updates_keep_the_nested_keys_they_leave_out() {
        // The Max 4 sends `box` with only the changed keys once a second, and a paused task with only `is_paused`.
        let known = merged(
            "multi_color_controller",
            &[
                json!({"box": {"b_endstop_state": 0, "box0_aht20_temp": 25.7}, "task": {"current_step": "EXT_BITE", "is_paused": false}, "extra": {"filament_info": {"filament_id": "QFA00", "min_temp": 190}}}),
                json!({"box": {"box0_aht20_temp": 25.76}, "task": {"is_paused": true}, "extra": {"filament_info": {"min_temp": 200}}}),
            ],
        );
        assert_eq!(known["box"], json!({"b_endstop_state": 0, "box0_aht20_temp": 25.76}));
        assert_eq!(known["task"], json!({"current_step": "EXT_BITE", "is_paused": true}));
        assert_eq!(
            known["extra"]["filament_info"],
            json!({"filament_id": "QFA00", "min_temp": 200})
        );
    }

    #[test]
    fn other_objects_fields_arrive_whole() {
        let known = merged(
            "box_extras",
            &[
                json!({"buffer": {"photo0": true, "photo1": false}}),
                json!({"buffer": {"photo0": false}}),
            ],
        );
        assert_eq!(known["buffer"], json!({"photo0": false}));
    }
}
