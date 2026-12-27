# Changelog

All notable changes to the `pin` plugin are documented here.
This project adheres to [Semantic Versioning](https://semver.org/).

## 0.1.0 — 2026-12-27

First release: types of subagents pinned to a model and an effort in `~/.mindfunnel/subagents.json`, by default
`deep-researcher` to Opus at `xhigh`. `agent.spawn` sets the model, `turn.step` the effort. A workflow's
agents get the effort where its script asks for none.
