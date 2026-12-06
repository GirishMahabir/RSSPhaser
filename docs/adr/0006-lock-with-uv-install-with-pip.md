# 0006. Lock with uv, install with pip

- Status: Accepted (chosen at M1)
- Records: [V2_DESIGN section 9](../V2_DESIGN.md#9-open-source-deliverables) (supply chain: "tools to confirm at M1")

## Context

The design requires a dependency lock file with hashes and named pip-tools as the
candidate, to be confirmed at M1. The project supports several Python versions
(CI runs 3.12 and 3.15).

## Decision

Compile lock files with
`uv pip compile --universal --python-version 3.12 --generate-hashes`, which resolves
for every supported Python version and platform at once. Install with plain
`pip install --require-hashes -r requirements/dev.txt`, so contributors and the image
need only pip.

## Consequences

- One lock file serves all supported Python versions; some packages carry environment
  markers.
- Maintainers need uv to update locks; contributors do not.
- Hash checking is enforced at install time.
- Dependabot, pip-audit and the SBOM from section 9 build on these files.
