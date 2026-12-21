# JEV research

From a compatible ARC checkout, use an external state directory and a reviewed JEV revision. The JEV checkout must contain both comparison commits, the original engine revision and the approved package. Set `ARC_JEV_VENDOR` to the verified offline dependency directory and preload the pinned Rust image.

```sh
export ARC_HOME="$HOME/.local/share/arc"
./arc project register jev "$JEV_REPO" --revision "$APPROVED_SHA"
./arc project evaluate jev "$BASE_SHA" "$CANDIDATE_SHA"
./arc project run jev commission --help
./arc project run jev --help
```

See [research registration](docs/research-integration.md) for the separate campaign opt-in, budgets and cutover. Existing campaign instructions referring to `python -m campaigns.jev.commission` use `./arc project run jev commission` with the same arguments. For archived maintenance commands use a clean reviewed checkout and set `PYTHONPATH="$PWD:$JEV_REPO/.arc"` from the ARC directory. Archived patches document earlier revisions and are inactive.

Run tests from ARC with `PYTHONPATH="$PWD:$JEV_REPO/.arc" python3 -m unittest discover -s "$JEV_REPO/.arc/tests"`. Set `ARC_RUN_PRODUCT_FIXTURE=1` and `ARC_JEV_PRODUCT_REPO="$JEV_REPO"` for the additional offline transport and build fixtures.
