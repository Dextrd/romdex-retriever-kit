# Changelog

What changed in each release of the kit. Versions follow [semantic versioning](https://semver.org); while the major
version is 0, a minor version can change what a plugin has to write, and the notes say how.

## [Unreleased]

## [0.1.0]

- The first release, taken from the retrievers' own copies of `contract.py` and `main.py`.
- The contract's models are version 1.2's: a target's game, platform, releases, formats, `verifiedOnly` and `addOn`,
  and a candidate's region and formats. A manifest declares 1.2 unless it says otherwise.
- `Retriever` serves every route of the contract from the handlers a plugin registers, and sets the manifest's
  capabilities and checks from them.
- A request that isn't as the contract has it is answered with a 400 and the contract's error body, not FastAPI's 422;
  an unexpected error with a 500 and the contract's error body.
- A fetch Romdex asks for again with the same job ID answers with the job under way, without asking the plugin.
