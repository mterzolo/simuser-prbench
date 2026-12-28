# Verify an empty opening PR description

Related: [versioned product decisions](0009-versioned-product-decisions.md).

## Summary and motivation

GitHub edit history can return null for the original description of a PR. That alone cannot distinguish an empty description from unavailable text. An optional SHA-256 on the opening revision identifies the raw GH Archive event that independently records the empty description.

## Design and limits

Fetch reads the UTC opening hour from data.gharchive.org and caches the matching event line. The hash covers the line without its newline. Fetch and offline build both verify the digest, event type and action, repository, PR number and URL, creation and update timestamps, and opening base and head. The payload must explicitly contain a null or empty body. Only a single missing description at the exact opening timestamp is eligible. Later edits, missing history, ambiguous history and different revisions remain ineligible for this fallback. No archive metadata enters the simulator inputs. Existing inputs and task versions are unaffected.

## Validation and reproduction

A clean fetch requires curl and access to the public archive. Rebuilds need only the cached event. Tests exercise identity, timestamps, explicit body presence and cache integrity. Curator-provided text and inferring emptiness from edit history alone were rejected because neither verifies the historical body.
