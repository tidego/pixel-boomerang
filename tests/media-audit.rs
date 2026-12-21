// Offline test adapter, kept under tools/ in the private local runtime.
// Refuse terminal output so a media payload cannot accidentally reach a terminal.
#[path = "../client/replay_images.rs"]
mod replay_images;
use codex_protocol::models::ResponseItem;
use std::io::IsTerminal;

#[tokio::main(flavor = "multi_thread", worker_threads = 2)]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    if std::io::stdout().is_terminal() || !std::env::args().any(|s| s == "--local-pipe") {
        return Err("Use ./boomerang benchmark for an aggregate report".into());
    }
    let items: Vec<ResponseItem> = serde_json::from_reader(std::io::stdin().lock())?;
    if let Some(path) = std::env::var_os("AUDIT_ORIGINAL_REF") {
        let thread = std::env::var("AUDIT_THREAD").unwrap_or_else(|_| "audit-thread".into());
        let lookup =
            replay_images::history_original(&thread, &path.to_string_lossy(), items.iter());
        serde_json::to_writer(std::io::stdout().lock(), &lookup)?;
        return Ok(());
    }
    let original = items.clone();
    let begin = std::time::Instant::now();
    let result = if let Some(policy) = replay_images::configured_policy() {
        let a = replay_images::wire_copy(&items, &items, policy, "audit", "audit-thread").await;
        let first = begin.elapsed();
        let b = replay_images::wire_copy(&items, &items, policy, "audit", "audit-thread").await;
        eprintln!(
            "first_ms={} cached_ms={}",
            first.as_millis(),
            (begin.elapsed() - first).as_millis()
        );
        if a != b || items != original {
            return Err("source changed or results differed".into());
        }
        a.unwrap_or(items)
    } else {
        items
    };
    serde_json::to_writer(std::io::stdout().lock(), &result)?;
    Ok(())
}
