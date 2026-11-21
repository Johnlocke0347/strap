# Questions for PLE Competition Organizers (Draft — Not Sent)

1. **Harness-side `validate_ifc` in `serve` container vs. task container tools (`docs/models.md:182-183`, `docs/protocol.md:55,74-80`):**
   - `docs/models.md:177-183` prohibits provider-hosted tools and concludes *"Always use function tools that run inside the task container."*
   - `docs/protocol.md:55,74-80` gives the serve harness `read_file` to inspect files in the task container, and `kit/README.md:59-75` installs `/opt/harness/venv` dependencies at build time.
   - **Question:** Is a harness-side function tool (`validate_ifc`) that reads deliverables via TaskBridge `read_file` and runs an offline schema/geometry check (`ifcopenshell`) inside `/opt/harness/venv` (with zero network calls) permitted under the fair-play and tool rules, or must such validation scripts be written into and executed inside the task container via `exec` (`bash`)?

2. **Third-party routers during local development vs. final dev `artifacts/` (`docs/models.md:45-49`, `docs/rules.md:62-66,72`):**
   - `docs/models.md:45-49` allows any local LiteLLM or OpenAI-compatible proxy serving the `google-cloud/<id>` model name for local runs, whereas `docs/rules.md:62-66,72` requires submitted `artifacts/` to come from running the `model_api` declared in `submission.yaml`.
   - **Question:** May local dev runs use a third-party OpenAI-compatible router (such as OpenRouter serving `google/gemma-4-26b-a4b-it` or AI Studio `gemini/gemma-4-26b-a4b-it`) during development, and must the final committed `artifacts/` strictly be exported using Google Cloud Vertex AI (rather than OpenRouter/AI Studio) under `google-cloud/<id>`?

3. **Open-source `LICENSE` requirement for Kaggle entries (`ple-kit/README.md:133`, `ple-kit/LICENSE`):**
   - `google-research/ple` itself is licensed under Apache 2.0, while `docs/rules.md` and `ple-bench.com/competition/guide` do not state which license participant submissions must carry. (The Kaggle Rules page was JS-rendered/unavailable via non-browser HTTP fetch.)
   - **Question:** Is an OSI open-source `LICENSE` file required in the root of every submitted repository commit, and are both `Apache-2.0` and `MIT` accepted (specifically regarding proprietary or permissive dependencies/winner obligations)?

4. **Submission quota & submitting multiple harness variants for ablation:**
   - Exact submission count caps and multi-variant policies are hosted behind Kaggle's JS competition pages rather than in `google-research/ple/docs/rules.md` (which notes submission details live on `ple-bench.com`/Kaggle).
   - **Question:** How many total scored submissions / evaluations does an entrant/team receive across the competition, and may we submit controlled harness variants (e.g., `baseline` vs. `validate` vs. `validate_gate` ablations under separate entries) or only a single final selected entry?

5. **Generating dev-set `artifacts/` (`docs/rules.md:7-11,51-53`, `docs/models.md:32-33`, `kit/models.py:25`):**
   - `kit/models.py:25` notes the eight models are `"Served by the organizers on Google Cloud, at their cost"`, while `docs/rules.md:9-10` says `"You run it on your machine with eval/run.py, and the artifacts/ from that run go into your entry"`, and `docs/models.md:32-33` bills local Vertex AI proxy calls `"to that project"`.
   - **Question:** Must all 29-task dev-set `artifacts/` be generated entirely locally at the entrant's own compute/API expense, or is there any organizer-hosted / sponsored endpoint or grant mechanism for generating official dev `artifacts/`?
