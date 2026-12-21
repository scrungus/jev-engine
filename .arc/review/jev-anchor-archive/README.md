# Detached source-edit rejection archive

Exact base: 08f6de29893c008d9fffc831c9c7d8b2796053a2. Tested implementation: f51cdea9d55ad2348ed1592715c256f24f229015. The adjacent source-only patch has SHA-256 1f90a5203f4e7ffc6167b7698d9f1593c32375470b8e0c85e521a9a1bb80502d.

Three credential-free detached CLI tests passed for missing, duplicate and unique anchors with a stub provider and no cluster. The codec unit test passed. The pinned-CLI transport test was skipped. Reproduce with unittest discovery using test_detached_anchor_archive.py and test_source_edits.py.

Future rejected operations retain at most 2,048 bytes of validated source references. Offsets index characters in the pinned source; duplicate anchors identify the first occurrence only. Novel replacement text and the intended duplicate occurrence cannot be recovered. This review artifact contains source and synthetic tests only.
