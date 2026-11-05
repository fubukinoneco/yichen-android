# Immutable Inspiration Snapshot

Source root: `yichen-desktop-source` (upstream workspace). Destination: this directory's `upstream`.
Copied on 2026-10-02, preserving original relative paths and bytes. All 25 files
were compared against the source with SHA-256 in one copy/verification batch and
marked read-only. Do not edit, format, regenerate or patch files in `upstream`.

The frontend's algorithm, limits, templates, validation, controller, replacement,
retry, late-delivery handling, status store and original six regression files are
unchanged. The desktop runtime adapter is retained as source evidence but replaced
at bundle resolution with `mobile/host-adapter.tsx`; the timeout API resolves to
`mobile/host-api.ts`. Neither replacement edits the snapshot.

Paths below are relative to the source root and to `upstream`.

| File | SHA-256 |
| --- | --- |
| components/system/yichen.inspiration_generator/component.json | 625c70e8ebbb3c8a81cb9ef916316688815ed53ae3857639b50d892b9202ae27 |
| components/system/yichen.inspiration_generator/COMPONENT.md | 1796dbf2814bc9df5f9f9ae39fa06d3fac6c5f94311a438cad4684ac56f01fe3 |
| components/system/yichen.inspiration_generator/frontend/combination-parser.ts | e1723b3564f5bc4954d1289317e65f33ae435338c3cff2ae336bc545e3726037 |
| components/system/yichen.inspiration_generator/frontend/component-runtime-adapter.ts | 34fc4fc52b365318463bf6bbe0c5ec9a39c26e88933c666df63668da4193c729 |
| components/system/yichen.inspiration_generator/frontend/controller.ts | 73d24a956ec926e16ee2f8fb1e9095fc53a20bc7889a5b2ec229cf0bce98a91e |
| components/system/yichen.inspiration_generator/frontend/host-ports.ts | 364c141b4ad29182e45d8ec3919e60c5bb51b515fd4cfb0f707953da3dc9cf3a |
| components/system/yichen.inspiration_generator/frontend/index.tsx | a33f80fa7bd6d7a23cc8aed9998226ac8f248e40fb61c88fb2b5c0810779916a |
| components/system/yichen.inspiration_generator/frontend/inspiration-generator-renderer.tsx | d40028b449c87c0fef4ffddf6231d044fdd753307447e98d7be9d204f1473f0c |
| components/system/yichen.inspiration_generator/frontend/inspiration-generator-view.tsx | 2c64e3114d5c3f824da744c71504964bd229caecdb066cb063c41f57ea93a07b |
| components/system/yichen.inspiration_generator/frontend/inspiration-generator.css | 5d6565bedb671287066e92b5c2bf44f81e0afa7af0e7e4282cfc8772d07b4235 |
| components/system/yichen.inspiration_generator/frontend/instance-state-store.ts | acac8c2394875f37267a38937a25944b81b003d26b72c2f65bac0a2491ac33a7 |
| components/system/yichen.inspiration_generator/frontend/model.ts | e602cb852f10f014e954c22fc627c562e7b0891e511cf2f2325290c574dfaaa8 |
| components/system/yichen.inspiration_generator/frontend/prompt-builder.ts | 15a47586a281809b3dacc554a3042bc93e9271dc0dd85f97d1f668a260280eb5 |
| components/system/yichen.inspiration_generator/frontend/result-validator.ts | 24738d1402debf38e7afa06f9b8caf743baca59a0937090fafe23859c419634d |
| components/system/yichen.inspiration_generator/frontend/template-model.ts | 0056a87435ecf3bffefe084c84c570479b41f0a7138109a09fb15d25460a1904 |
| components/system/yichen.inspiration_generator/schemas/batch-response.schema.json | 2e3dfbebdc8782c436c623bc8c97551681be3bcc9f3a1981d62c4de3bf89dfe1 |
| components/system/yichen.inspiration_generator/schemas/instance-status.schema.json | a827c807f4829042298b0e890ea5c4b9595cd629401e181269d20108b605da1a |
| components/system/yichen.inspiration_generator/schemas/single-row-response.schema.json | b1322888efcc2dec4fc7e7537af5c8ed6753dc38d5652fc1b44a81730f35a28f |
| components/system/yichen.inspiration_generator/schemas/template.schema.json | 1d08a3a316b0beb1e18bb6d7d11f64b480001b674b16c3ee0a2607cbc2e2edb5 |
| apps/yichen-desktop-ui/tests/inspiration-generator-controller.test.ts | eb3ffa27a96a3947885a942098e811f6dc2d703b9b8df936a63a19b1dd8f3104 |
| apps/yichen-desktop-ui/tests/inspiration-generator-domain.test.ts | 4c41aa1c40051e937dc2ea647522a944f05b6b3f8c795cb9105f2baf6696f751 |
| apps/yichen-desktop-ui/tests/inspiration-generator-instance-state-handoff.test.ts | 436d2ed219f7ff420edb75af8f1a33dd4d0c61a9ddbf245aeeaaafe6dd26933f |
| apps/yichen-desktop-ui/tests/inspiration-generator-instance-state-store.test.ts | ffe32b1d61fc800655c182d05973713b944d2792e76485bb9c65b1e3d1487a33 |
| apps/yichen-desktop-ui/tests/inspiration-generator-renderer.test.ts | ffd5fb9738a094f18b1c8be0662e9e27f5c991f2c4b8f91112b70bc9b751183e |
| apps/yichen-desktop-ui/tests/inspiration-generator-save-view.test.tsx | 0817c70b262f447c5942764e96f75d35d5005fc990bfa3c17b3cc489c785cf02 |
