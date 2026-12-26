#!/usr/bin/env node
// Starts the Python server of the same version through uv, which downloads it on the first run.
"use strict";

const { spawn } = require("node:child_process");
const { version } = require("../package.json");

const child = spawn("uvx", [`redpencil@${version}`, ...process.argv.slice(2)], { stdio: "inherit" });

child.on("error", (error) => {
  // stdout carries the MCP messages, so problems go to stderr.
  console.error(
    error.code === "ENOENT"
      ? "Redpencil needs uv. Install it from https://docs.astral.sh/uv/ and try again."
      : `Redpencil could not start: ${error.message}`,
  );
  process.exit(1);
});
child.on("exit", (code, signal) => process.exit(signal ? 1 : code));
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => child.kill(signal));
