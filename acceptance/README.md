# Exhaustive search acceptance

Inside the provisioned, isolated Winnow scorer environment, mount the pinned executable and adapter at their documented paths. Start with an unused output directory path. The runner creates its databases and aggregate report there. Run with Python 3 and assertions enabled.

```sh
python3 acceptance/exact_scope_acceptance.py --engine /code/jev-engine --adapter-manifest acceptance/scorer.json --fixture acceptance/fixture.json --out /cache/results
```

A nonzero exit or an interrupted run is incomplete. The fixture is synthetic. Cold refers to the relation cache. Direct reference calls can already have warmed the model.
