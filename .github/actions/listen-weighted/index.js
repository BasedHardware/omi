// Runs the protected rollout in the JavaScript action runtime so stage requests can be uploaded during the bake.
const { spawnSync } = require("node:child_process");
const path = require("node:path");

const workspace = process.env.GITHUB_WORKSPACE;
const argvFile = path.join(process.env.RUNNER_TEMP, "listen-weighted.argv");
const prepare = spawnSync("python3", [
  ".github/scripts/listen_overlay_evidence.py", "argv",
  "--root", workspace, "--output", argvFile,
  "--release", process.env.LISTEN_RELEASE,
  "--image-reference", process.env.LISTEN_WEIGHTED_IMAGE, "--environment", "prod",
  "--project", process.env.LISTEN_PROJECT, "--runtime-project", process.env.LISTEN_RUNTIME_PROJECT,
], { cwd: workspace, stdio: "inherit" });

if (prepare.error || prepare.status !== 0) {
  throw prepare.error ?? new Error("Could not prepare the protected Listen command");
}

const rollout = spawnSync("python3", [
  "-m", "scripts.listen_canary_cloud", "run", "--argv-file", argvFile,
], {
  cwd: path.join(workspace, "backend"),
  stdio: "inherit",
  env: {
    ...process.env,
    LISTEN_ARTIFACT_NODE: process.execPath,
    LISTEN_ARTIFACT_UPLOADER: path.join(workspace, ".github/listen-artifact-uploader/dist/upload/index.js"),
  },
});

if (rollout.error || rollout.status !== 0) {
  throw rollout.error ?? new Error("The weighted Listen rollout did not complete");
}
