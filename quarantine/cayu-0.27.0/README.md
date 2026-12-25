# Quarantine: CAYU 0.27.0 integration

This directory preserves the retired SCC-embedded CAYU 0.27.0-era integration for forensic reference only.

It is not part of the active SCC-CAYU 0.28.0 runtime. Do not import, execute, configure, or restore these files into the active deployment.

The canonical operational engine and host composition live in the separate SCC-CAYU repository. SCC remains the governance authority. No database sharing or parallel task engine is authorized by this archive.

The original bootstrap test is retained as `legacy-test-scc-cayu-bootstrap.py.disabled` and is intentionally excluded from pytest discovery. Its previous CI skip was not evidence of CAYU 0.28.0 compatibility.
