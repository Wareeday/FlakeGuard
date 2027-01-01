const v = require("vscode");
const exec = require("node:util").promisify(
  require("node:child_process").execFile,
);
function activate(context) {
  const { window, workspace } = v;
  const panels = new Map();
  async function run(folder, mode, format, extra = []) {
    const cfg = workspace.getConfiguration("flakeguard", folder.uri);
    const args = [
      "-I",
      "-X",
      "utf8",
      context.asAbsolutePath("src/flakeguard.py"),
      mode,
      "--scope=" + cfg.get("scope", "default"),
      "--window=" + cfg.get("window", 30),
      "--format=" + format,
      ...extra,
    ];
    try {
      const { stdout } = await exec(
        process.platform === "win32" ? "python" : "python3",
        args,
        {
          cwd: folder.uri.fsPath,
          windowsHide: true,
          timeout: 120000,
          maxBuffer: 32 * 1024 * 1024,
        },
      );
      return stdout;
    } catch (e) {
      throw Error(
        e.code === "ENOENT"
          ? "Install Python 3.10+ and make sure it is on PATH."
          : e.stderr?.trim() || e.message,
      );
    }
  }
  async function show(folder, mode = "report", extra = []) {
    const source = await run(folder, mode, "html", extra);
    const key = folder.uri.toString();
    let panel = panels.get(key);
    if (!panel) {
      panel = window.createWebviewPanel(
        "flakeguard.history",
        "FlakeGuard · " + folder.name,
        v.ViewColumn.Active,
        { enableScripts: true, localResourceRoots: [] },
      );
      panels.set(key, panel);
      panel.onDidDispose(() => panels.delete(key));
    } else panel.reveal();
    panel.webview.html = source;
    return true;
  }
  async function action(cmd) {
    const folders = workspace.workspaceFolders || [];
    if (!folders.length) throw Error("Open a local workspace folder first.");
    const folder =
      folders.length === 1
        ? folders[0]
        : await window.showWorkspaceFolderPick();
    if (!folder) return;
    if (cmd === "dashboard") return show(folder);
    if (cmd === "summary") {
      await v.env.clipboard.writeText(await run(folder, "report", "markdown"));
      window.setStatusBarMessage("FlakeGuard · Markdown summary copied", 2500);
      return true;
    }
    const files = await window.showOpenDialog({
      defaultUri: folder.uri,
      canSelectMany: true,
      openLabel: "Import as one run",
      filters: { "JUnit XML": ["xml"] },
    });
    if (!files?.length) return;
    const revision = await window.showInputBox({
      title: "Revision tested",
      prompt:
        "Optional commit SHA. Leave blank for uncommitted or unknown revisions.",
    });
    if (revision === undefined) return;
    const runId = await window.showInputBox({
      title: "Run ID",
      value: new Date().toISOString(),
      prompt: "Reuse an ID to avoid counting the same run twice.",
    });
    if (!runId) return;
    return show(folder, "record", [
      "--revision=" + revision,
      "--run-id=" + runId,
      "--",
      ...files.map((f) => f.fsPath),
    ]);
  }
  for (const cmd of ["dashboard", "record", "summary"])
    context.subscriptions.push(
      v.commands.registerCommand("flakeguard." + cmd, () =>
        action(cmd).catch((e) => {
          window.showErrorMessage(e.message);
        }),
      ),
    );
  context.subscriptions.push({
    dispose() {
      for (const panel of panels.values()) panel.dispose();
    },
  });
}
module.exports = { activate };
