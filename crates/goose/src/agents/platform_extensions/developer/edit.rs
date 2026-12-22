use std::fs;
use std::path::{Path, PathBuf};

use rmcp::model::{Annotations, CallToolResult, ContentBlock, TextContent};
use schemars::JsonSchema;
use serde::Deserialize;

const NO_MATCH_PREVIEW_LINES: usize = 20;

#[derive(Debug, Deserialize, JsonSchema)]
pub struct FileWriteParams {
    pub path: String,
    pub content: String,
}

#[derive(Debug, Deserialize, JsonSchema)]
pub struct FileEditParams {
    pub path: String,
    /// Text to find. Omit it to append `after` at the end of the file.
    #[serde(default)]
    pub before: String,
    /// What to write in its place. Omit it (or pass "") to delete the text found.
    #[serde(default)]
    pub after: String,
}

pub struct EditTools;

fn visible_text(text: impl Into<String>) -> ContentBlock {
    ContentBlock::Text(
        TextContent::new(text).with_annotations(Annotations::default().with_priority(0.0)),
    )
}

impl EditTools {
    pub fn new() -> Self {
        Self
    }

    #[cfg(test)]
    fn file_write(&self, params: FileWriteParams) -> CallToolResult {
        self.file_write_with_cwd(params, None)
    }

    pub fn file_write_with_cwd(
        &self,
        params: FileWriteParams,
        working_dir: Option<&Path>,
    ) -> CallToolResult {
        let path = resolve_path(&params.path, working_dir);

        if let Some(parent) = path.parent() {
            if !parent.as_os_str().is_empty() && !parent.exists() {
                if let Err(error) = fs::create_dir_all(parent) {
                    return CallToolResult::error(vec![visible_text(format!(
                        "Failed to create directory {}: {}",
                        parent.display(),
                        error
                    ))]);
                }
            }
        }

        let is_new = !path.exists();

        match fs::write(path, &params.content) {
            Ok(()) => {
                let line_count = params.content.lines().count();
                let action = if is_new { "Created" } else { "Wrote" };
                CallToolResult::success(vec![visible_text(format!(
                    "{} {} ({} lines)",
                    action, params.path, line_count
                ))])
            }
            Err(error) => CallToolResult::error(vec![visible_text(format!(
                "Failed to write {}: {}",
                params.path, error
            ))]),
        }
    }

    #[cfg(test)]
    fn file_edit(&self, params: FileEditParams) -> CallToolResult {
        self.file_edit_with_cwd(params, None)
    }

    pub fn file_edit_with_cwd(
        &self,
        params: FileEditParams,
        working_dir: Option<&Path>,
    ) -> CallToolResult {
        let path = resolve_path(&params.path, working_dir);

        let content = match fs::read_to_string(&path) {
            Ok(c) => c,
            Err(error) => {
                return CallToolResult::error(vec![visible_text(format!(
                    "Failed to read {}: {}",
                    params.path, error
                ))]);
            }
        };

        // An omitted argument is not a mistake: the tool documents deleting by leaving
        // `after` empty, so require nothing the operation can do without.
        if params.before.is_empty() && params.after.is_empty() {
            return CallToolResult::error(vec![visible_text(format!(
                "Nothing to do for {}: pass `before` (text to find, then `after` replaces or                  deletes it) or `after` (appended to the end of the file).",
                params.path
            ))]);
        }
        let new_content = if params.before.is_empty() {
            append_text(&content, &params.after)
        } else {
            match string_replace(&content, &params.before, &params.after) {
                Ok(c) => c,
                Err(msg) => {
                    return CallToolResult::error(vec![visible_text(msg)]);
                }
            }
        };
        match fs::write(&path, &new_content) {
            Ok(()) => {
                let old_lines = params.before.lines().count();
                let new_lines = params.after.lines().count();
                CallToolResult::success(vec![visible_text(format!(
                    "Edited {} ({} lines -> {} lines)",
                    params.path, old_lines, new_lines
                ))])
            }
            Err(error) => CallToolResult::error(vec![visible_text(format!(
                "Failed to write {}: {}",
                params.path, error
            ))]),
        }
    }
}

impl Default for EditTools {
    fn default() -> Self {
        Self::new()
    }
}

fn string_replace(content: &str, before: &str, after: &str) -> Result<String, String> {
    let matches: Vec<_> = content.match_indices(before).collect();

    if matches.is_empty() {
        match replace_across_line_endings(content, before, after) {
            Folded::Applied(text) => return Ok(text),
            Folded::NoChange => {
                return Err(
                    "No change made: the replacement text is identical to the matched text."
                        .to_string(),
                )
            }
            Folded::Ambiguous(n) => {
                return Err(format!(
                    "Found {} matches once line endings are folded. Please provide more                      context to identify a unique match.",
                    n
                ))
            }
            Folded::None => {}
        }
    }

    match matches.len() {
        0 => {
            let suggestion = find_similar_context(content, before);
            let mut msg = "No match found for the specified text.".to_string();
            if let Some(hint) = suggestion {
                msg.push_str(&format!("\n\nDid you mean:\n```\n{}\n```", hint));
            }
            let preview = build_file_preview(content, NO_MATCH_PREVIEW_LINES);
            msg.push_str(&format!("\n\nFile preview:\n```\n{}\n```", preview));
            Err(msg)
        }
        1 => {
            if before == after {
                return Err(
                    "No change made: the replacement text is identical to the matched text."
                        .to_string(),
                );
            }
            Ok(content.replacen(before, after, 1))
        }
        n => {
            let mut msg = format!(
                "Found {} matches. Please provide more context to identify a unique match:\n",
                n
            );

            for (i, (pos, _)) in matches.iter().enumerate().take(2) {
                let line_num = count_lines_before(content, *pos);
                let context = get_line_context(content, line_num, 1);
                msg.push_str(&format!(
                    "\nMatch {} (line {}):\n```\n{}\n```",
                    i + 1,
                    line_num,
                    context
                ));
            }

            if n > 2 {
                msg.push_str(&format!("\n\n...and {} more", n - 2));
            }

            Err(msg)
        }
    }
}

/// Add `after` to the end of `content`, in the file's own line-ending style, without ever
/// gluing two tokens together: a break is added when the file does not already end with one.
fn append_text(content: &str, after: &str) -> String {
    let crlf = content.matches("\r\n").count();
    let lone_lf = content.matches('\n').count().saturating_sub(crlf);
    let style = if crlf > lone_lf { "\r\n" } else { "\n" };
    let ends_with_break = content.ends_with('\n');
    let mut out = content.to_string();
    if !out.is_empty() && !ends_with_break {
        out.push_str(style);
    }
    let mut body = after.replace("\r\n", "\n").replace("\n", style);
    // A file that ended on its own line should still do so after the append, instead of
    // leaving the next writer to glue onto the last line.
    if ends_with_break && !body.ends_with('\n') {
        body.push_str(style);
    }
    out.push_str(&body);
    out
}

/// Outcome of matching with CRLF and LF treated as the same break.
enum Folded {
    Applied(String),
    /// The only match found is already exactly what `after` would write.
    NoChange,
    /// More than one match once breaks are folded: the caller needs more context.
    Ambiguous(usize),
    None,
}

/// Match `before` treating CRLF and LF as the same line break, and splice `after` into the
/// original bytes.
///
/// The tool used to match `before` byte for byte. Files checked out on Windows carry CRLF -
/// every `.rs`, `.ts` and `.tsx` here does - while an agent writes an anchor with LF, so a
/// correct edit failed as "No match found" and the call was counted against the run. Same
/// text with different breaks is the same text. The replacement is written in the style the
/// file already uses, and nothing outside the matched span is touched.
fn replace_across_line_endings(content: &str, before: &str, after: &str) -> Folded {
    if before.is_empty() || !(content.contains("\r\n") || before.contains("\r\n")) {
        return Folded::None;
    }

    let (folded_content, offsets) = fold_newlines(content);
    let (folded_before, _) = fold_newlines(before);
    if folded_before.is_empty() {
        return Folded::None;
    }

    let hits: Vec<usize> = folded_content
        .match_indices(folded_before.as_str())
        .map(|(index, _)| index)
        .collect();

    match hits.len() {
        0 => Folded::None,
        1 => {
            let start = offsets[hits[0]];
            let end = offsets[hits[0] + folded_before.len()];
            // Write the replacement in the style the file already uses, judged by which
            // break dominates, so a mixed file is not dragged to CRLF by one stray pair.
            let crlf = content.matches("\r\n").count();
            let lone_lf = content.matches('\n').count().saturating_sub(crlf);
            let style = if crlf > lone_lf { "\r\n" } else { "\n" };
            let replacement = after.replace("\r\n", "\n").replace("\n", style);
            if content.get(start..end) == Some(replacement.as_str()) {
                return Folded::NoChange;
            }
            // The offsets come from fold_newlines and are char boundaries; `get` keeps this
            // checked rather than indexing.
            Folded::Applied(format!(
                "{}{}{}",
                content.get(..start).unwrap_or(""),
                replacement,
                content.get(end..).unwrap_or("")
            ))
        }
        n => Folded::Ambiguous(n),
    }
}

/// Strip the CR of every CRLF, and record where each surviving byte came from in the
/// original, so a match found in the folded text can be spliced back into the original.
/// The final entry is the length of the original, which is where a match ending at the
/// very end of the file stops.
fn fold_newlines(text: &str) -> (String, Vec<usize>) {
    let bytes = text.as_bytes();
    let mut folded = String::with_capacity(bytes.len());
    let mut offsets: Vec<usize> = Vec::with_capacity(bytes.len() + 1);
    let mut pending_cr: Option<usize> = None;
    for (index, ch) in text.char_indices() {
        // drop only the CR of a CRLF pair; a lone CR is content, not a break
        if ch == '\r' && bytes.get(index + 1) == Some(&b'\n') {
            pending_cr = Some(index);
            continue;
        }
        folded.push(ch);
        // The pair travels together: the LF is attributed to the CR that precedes it, so a
        // match boundary that falls just before an LF in the folded text lands before the
        // whole CRLF in the original and leaves that break outside the replaced span.
        let origin = pending_cr.take().unwrap_or(index);
        for _ in 0..ch.len_utf8() {
            offsets.push(origin);
        }
    }
    offsets.push(bytes.len());
    (folded, offsets)
}

pub(super) fn resolve_path(path: &str, working_dir: Option<&Path>) -> PathBuf {
    let path = PathBuf::from(path);
    if path.is_absolute() {
        path
    } else {
        working_dir
            .map(Path::to_path_buf)
            .or_else(|| std::env::current_dir().ok())
            .unwrap_or_else(|| PathBuf::from("."))
            .join(path)
    }
}

fn count_lines_before(content: &str, byte_pos: usize) -> usize {
    content
        .char_indices()
        .take_while(|(i, _)| *i < byte_pos)
        .filter(|(_, c)| *c == '\n')
        .count()
        + 1
}

fn get_line_context(content: &str, target_line: usize, context: usize) -> String {
    let lines: Vec<&str> = content.lines().collect();
    let start = target_line.saturating_sub(context + 1);
    let end = (target_line + context).min(lines.len());

    lines[start..end].join("\n")
}

fn find_similar_context(content: &str, search: &str) -> Option<String> {
    let first_line = search.lines().next()?.trim();
    if first_line.is_empty() {
        return None;
    }

    for (i, line) in content.lines().enumerate() {
        if line.contains(first_line) || first_line.contains(line.trim()) {
            return Some(get_line_context(content, i + 1, 2));
        }
    }

    None
}

fn build_file_preview(content: &str, max_lines: usize) -> String {
    if content.is_empty() {
        return "(file is empty)".to_string();
    }

    let lines: Vec<&str> = content.lines().collect();
    let preview_end = lines.len().min(max_lines);
    let mut preview = lines[..preview_end]
        .iter()
        .enumerate()
        .map(|(index, line)| format!("{:>4}: {}", index + 1, line))
        .collect::<Vec<_>>()
        .join("\n");

    if lines.len() > preview_end {
        preview.push_str(&format!("\n... ({} more lines)", lines.len() - preview_end));
    }

    preview
}

#[cfg(test)]
mod tests {
    use super::*;
    use rmcp::model::ContentBlock;
    use std::fs;
    use tempfile::TempDir;

    fn setup() -> TempDir {
        tempfile::tempdir().unwrap()
    }

    fn extract_text(result: &CallToolResult) -> &str {
        match &result.content[0] {
            ContentBlock::Text(text) => &text.text,
            _ => panic!("expected text"),
        }
    }

    #[test]
    fn test_file_write_new() {
        let dir = setup();
        let path = dir.path().join("new_file.txt");
        let tools = EditTools::new();

        let result = tools.file_write(FileWriteParams {
            path: path.to_string_lossy().to_string(),
            content: "Hello, world!\nLine 2".to_string(),
        });

        assert!(!result.is_error.unwrap_or(false));
        assert!(path.exists());
        assert_eq!(fs::read_to_string(&path).unwrap(), "Hello, world!\nLine 2");
    }

    #[test]
    fn test_file_write_overwrite() {
        let dir = setup();
        let path = dir.path().join("existing.txt");
        fs::write(&path, "old content").unwrap();
        let tools = EditTools::new();

        let result = tools.file_write(FileWriteParams {
            path: path.to_string_lossy().to_string(),
            content: "new content".to_string(),
        });

        assert!(!result.is_error.unwrap_or(false));
        assert_eq!(fs::read_to_string(&path).unwrap(), "new content");
    }

    #[test]
    fn test_file_write_creates_dirs() {
        let dir = setup();
        let path = dir.path().join("a/b/c/file.txt");
        let tools = EditTools::new();

        let result = tools.file_write(FileWriteParams {
            path: path.to_string_lossy().to_string(),
            content: "nested".to_string(),
        });

        assert!(!result.is_error.unwrap_or(false));
        assert!(path.exists());
    }

    #[test]
    fn test_file_edit_single_match() {
        let dir = setup();
        let path = dir.path().join("edit.txt");
        fs::write(&path, "fn foo() {\n    println!(\"hello\");\n}").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "println!(\"hello\");".to_string(),
            after: "println!(\"world\");".to_string(),
        });

        assert!(!result.is_error.unwrap_or(false));
        let content = fs::read_to_string(&path).unwrap();
        assert!(content.contains("println!(\"world\");"));
        assert!(!content.contains("println!(\"hello\");"));
    }

    #[test]
    fn test_file_edit_no_match() {
        let dir = setup();
        let path = dir.path().join("edit.txt");
        fs::write(&path, "some content").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "nonexistent".to_string(),
            after: "replacement".to_string(),
        });

        assert!(result.is_error.unwrap_or(false));
        let text = extract_text(&result);
        assert!(text.contains("No match found"));
        assert!(text.contains("File preview:"));
        assert!(text.contains("some content"));
    }

    #[test]
    fn test_file_edit_multiple_matches() {
        let dir = setup();
        let path = dir.path().join("edit.txt");
        fs::write(&path, "foo\nbar\nfoo\nbaz").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "foo".to_string(),
            after: "qux".to_string(),
        });

        assert!(result.is_error.unwrap_or(false));
        assert_eq!(fs::read_to_string(&path).unwrap(), "foo\nbar\nfoo\nbaz");
    }

    #[test]
    fn test_file_edit_delete() {
        let dir = setup();
        let path = dir.path().join("edit.txt");
        fs::write(&path, "keep\ndelete me\nkeep").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "\ndelete me".to_string(),
            after: "".to_string(),
        });

        assert!(!result.is_error.unwrap_or(false));
        assert_eq!(fs::read_to_string(&path).unwrap(), "keep\nkeep");
    }

    #[test]
    fn test_file_write_resolves_relative_paths_from_working_dir() {
        let dir = setup();
        let tools = EditTools::new();

        let result = tools.file_write_with_cwd(
            FileWriteParams {
                path: "relative.txt".to_string(),
                content: "relative write".to_string(),
            },
            Some(dir.path()),
        );

        assert!(!result.is_error.unwrap_or(false));
        assert_eq!(
            fs::read_to_string(dir.path().join("relative.txt")).unwrap(),
            "relative write"
        );
    }

    #[test]
    fn test_file_edit_identical_before_after_is_error() {
        let dir = setup();
        let path = dir.path().join("edit.txt");
        let original = "hello world\n";
        fs::write(&path, original).unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "hello".to_string(),
            after: "hello".to_string(),
        });

        assert!(
            result.is_error.unwrap_or(false),
            "expected an error for a no-op edit, got: {}",
            extract_text(&result)
        );
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            original,
            "a no-op edit must not rewrite the file"
        );
    }

    #[test]
    fn test_string_replace_identical_before_after_is_error() {
        // The no-op guard lives in the shared replacement path so that both
        // the developer `edit` tool and the ACP `edit` override reject it.
        let result = string_replace("hello world\n", "hello", "hello");
        assert!(
            result.is_err(),
            "expected an error for a no-op replacement, got: {result:?}"
        );
    }

    #[test]
    fn test_string_replace_normal_edit_still_succeeds() {
        let result = string_replace("hello world\n", "hello", "goodbye");
        assert_eq!(result, Ok("goodbye world\n".to_string()));
    }

    #[test]
    fn an_edit_with_no_after_deletes_the_matched_text() {
        let dir = setup();
        let path = dir.path().join("drop.txt");
        fs::write(&path, "keep\nDROP\nkeep2\n").unwrap();
        let tools = EditTools::new();

        // only path + before: `after` is not required
        let params: FileEditParams =
            serde_json::from_value(serde_json::json!({ "path": path, "before": "DROP\n" }))
                .unwrap();
        let result = tools.file_edit(params);

        assert!(
            !result.is_error.unwrap_or(false),
            "{}",
            extract_text(&result)
        );
        assert_eq!(fs::read_to_string(&path).unwrap(), "keep\nkeep2\n");
    }

    #[test]
    fn an_edit_with_no_before_appends_in_the_files_style() {
        let dir = setup();
        let path = dir.path().join("append.rs");
        fs::write(&path, "fn a() {}\r\n").unwrap();
        let tools = EditTools::new();

        let params: FileEditParams = serde_json::from_value(serde_json::json!({
            "path": path,
            "after": "fn b() {}",
        }))
        .unwrap();
        let result = tools.file_edit(params);

        assert!(
            !result.is_error.unwrap_or(false),
            "{}",
            extract_text(&result)
        );
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "fn a() {}\r\nfn b() {}\r\n"
        );
    }

    #[test]
    fn appending_never_glues_two_tokens_together() {
        let dir = setup();
        let path = dir.path().join("tight.txt");
        fs::write(&path, "no trailing break").unwrap();
        let tools = EditTools::new();

        let params: FileEditParams =
            serde_json::from_value(serde_json::json!({ "path": path, "after": "appended" }))
                .unwrap();
        let result = tools.file_edit(params);

        assert!(
            !result.is_error.unwrap_or(false),
            "{}",
            extract_text(&result)
        );
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "no trailing break\nappended"
        );
    }

    #[test]
    fn an_edit_with_neither_argument_asks_for_one() {
        let dir = setup();
        let path = dir.path().join("empty.txt");
        fs::write(&path, "x").unwrap();
        let tools = EditTools::new();

        let params: FileEditParams =
            serde_json::from_value(serde_json::json!({ "path": path })).unwrap();
        let result = tools.file_edit(params);

        assert!(result.is_error.unwrap_or(false));
        let text = extract_text(&result);
        assert!(text.contains("Nothing to do"), "{text}");
        assert!(
            !text.contains("missing field"),
            "must not be a serde complaint: {text}"
        );
    }

    #[test]
    fn a_crlf_file_edits_with_an_lf_anchor_and_keeps_its_style() {
        let dir = setup();
        let path = dir.path().join("crlf.rs");
        fs::write(&path, "fn a() {\r\n    let x = 1;\r\n}\r\n").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "fn a() {\n    let x = 1;\n}".to_string(),
            after: "fn a() {\n    let x = 2;\n}".to_string(),
        });

        assert!(
            !result.is_error.unwrap_or(false),
            "{}",
            extract_text(&result)
        );
        // the replacement is written in the file's own CRLF style, nothing else moved
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "fn a() {\r\n    let x = 2;\r\n}\r\n"
        );
    }

    #[test]
    fn an_lf_file_edits_with_a_crlf_anchor_and_stays_lf() {
        let dir = setup();
        let path = dir.path().join("lf.txt");
        fs::write(&path, "one\ntwo\nthree\n").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "one\r\ntwo".to_string(),
            after: "uno\r\ndos".to_string(),
        });

        assert!(
            !result.is_error.unwrap_or(false),
            "{}",
            extract_text(&result)
        );
        assert_eq!(fs::read_to_string(&path).unwrap(), "uno\ndos\nthree\n");
    }

    #[test]
    fn a_real_miss_still_reports_no_match() {
        let dir = setup();
        let path = dir.path().join("crlf.rs");
        fs::write(&path, "fn a() {\r\n    let x = 1;\r\n}\r\n").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "fn a() {\n    let z = 9;\n}".to_string(),
            after: "whatever".to_string(),
        });

        assert!(result.is_error.unwrap_or(false));
        assert!(extract_text(&result).contains("No match found"));
    }

    #[test]
    fn folding_says_ambiguous_rather_than_no_match_when_it_matches_twice() {
        let dir = setup();
        let path = dir.path().join("twice.rs");
        fs::write(&path, "let a = 1;\r\nlet a = 1;\r\n").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "let a = 1;\n".to_string(),
            after: "let b = 2;\n".to_string(),
        });

        assert!(result.is_error.unwrap_or(false));
        let text = extract_text(&result);
        assert!(text.contains("2 matches"), "{text}");
        assert!(!text.contains("No match found"), "{text}");
    }

    #[test]
    fn an_anchor_that_only_differs_in_line_endings_is_a_no_change() {
        let dir = setup();
        let path = dir.path().join("noop.rs");
        fs::write(&path, "keep\r\nme\r\n").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "keep\nme\n".to_string(),
            after: "keep\nme\n".to_string(),
        });

        assert!(result.is_error.unwrap_or(false));
        assert!(extract_text(&result).contains("No change made"));
    }

    #[test]
    fn a_single_line_anchor_in_a_crlf_file_still_edits() {
        let dir = setup();
        let path = dir.path().join("one.rs");
        fs::write(&path, "let x = 1;\r\nlet y = 2;\r\n").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit(FileEditParams {
            path: path.to_string_lossy().to_string(),
            before: "let y = 2;".to_string(),
            after: "let y = 3;".to_string(),
        });

        assert!(
            !result.is_error.unwrap_or(false),
            "{}",
            extract_text(&result)
        );
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "let x = 1;\r\nlet y = 3;\r\n"
        );
    }

    #[test]
    fn test_file_edit_resolves_relative_paths_from_working_dir() {
        let dir = setup();
        fs::write(dir.path().join("relative-edit.txt"), "before").unwrap();
        let tools = EditTools::new();

        let result = tools.file_edit_with_cwd(
            FileEditParams {
                path: "relative-edit.txt".to_string(),
                before: "before".to_string(),
                after: "after".to_string(),
            },
            Some(dir.path()),
        );

        assert!(!result.is_error.unwrap_or(false));
        assert_eq!(
            fs::read_to_string(dir.path().join("relative-edit.txt")).unwrap(),
            "after"
        );
    }
}
