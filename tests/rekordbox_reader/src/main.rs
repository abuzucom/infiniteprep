//! Read a rekordbox XML file with an independent parser and print it as JSON.
//!
//! Arguments: the XML file, then a text file with one audio path per line. The reader looks
//! up each audio file, so the program registers the paths as known files first.

use openanalysis_convert::adapter;
use openanalysis_convert::probe::{Ctx, FileInfo, HeaderCase};
use std::error::Error;
use std::path::PathBuf;

const ADAPTER: &str = "rekordbox-xml";

fn known_file(path: &str) -> FileInfo {
    FileInfo {
        path: PathBuf::from(path),
        container: "wav",
        audio_sha256: None,
        file_sha256: None,
        size_bytes: 1,
        case: HeaderCase::NoTrimming,
        mp3_header_frame: false,
        sample_rate: None,
    }
}

fn main() -> Result<(), Box<dyn Error>> {
    let arguments: Vec<String> = std::env::args().collect();
    let [_, library, path_list] = arguments.as_slice() else {
        return Err("Pass the XML file and the path list.".into());
    };
    let mut context = Ctx::new(None);
    for path in std::fs::read_to_string(path_list)?.lines() {
        context.prime(&PathBuf::from(path), known_file(path));
    }
    let reader = adapter(ADAPTER).ok_or("The reader lacks the rekordbox XML adapter.")?;
    let outcome = reader.read(&PathBuf::from(library), &mut context)?;
    let notes: Vec<String> = outcome
        .skipped
        .iter()
        .chain(&outcome.issues)
        .map(|note| format!("{}: {}", note.what, note.why))
        .collect();
    println!(
        "{}",
        serde_json::json!({ "document": outcome.doc, "notes": notes })
    );
    Ok(())
}
