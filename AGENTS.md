# AGENTS Instructions

## Ownership

- The game owns its settings files while it runs. The app writes them only while the game is closed.
- Mod Organizer 2 owns the state and the order of mods. The app reads `modlist.txt`, and only a GAMMA update writes it.
- GAMMA owns the mod folders that it ships and the files of `modpack_patches`. Only `engine/apply.py` writes them, and only while its job file exists.
- GAMMA owns `ReShade.ini`. The app changes only the line `PresetPath`, so the hotkeys and paths of the user stay. Two actions write the whole file of GAMMA: `add-missing` when the file is missing, and `reinstall` also when it is damaged.

## Code

- Load the `code-quality` skill before you change code.
- Keep GTK imports inside `app.py` and `ui/`. The CLI and the tests use the other modules without a display.
- Treat each path of the game as a setting. Other users have other folders.
- Send no request to ModDB in a test. The local server of `tests/site_server.py` stands in for each site.
- Do not add a way around a bot check of ModDB. The user passes it in the browser.
- Change the files of Steam only while Steam is closed, and make a backup first. Of `shortcuts.vdf`, change only the name, the icon and the launch options of the own entry. Of the pictures, change only the ones of its number. Never open `config.vdf`, `localconfig.vdf` or `loginusers.vdf`. Never show the number of an account or another entry.
- Run mod scripts only inside the `bwrap` sandbox. They are third-party code.
- Name the source file and the author, Mord3rca, in each file that derives from `gamma-launcher`. Its license requires the notice.
- Add a Traditional Chinese entry to `i18n.py` for each new text of the app.
- Give each new option, command and configuration key its description at the declaration. The reference pages come from there.

## Files from other projects

- Add a file only when its license allows distribution. Name its origin and license in the `README.md` of its folder.
- Keep the content of these files unchanged, so that a reader can compare them with their origin.
- Do not add `Clarity.fx` or `Clarity2.fx`. They have no license.

## Game files

- Develop and test on copies. Write to a real install only after the user approves that write.
- Call `require_idle` before each new write to an install. A write during an unfinished update mixes two versions.
- Never print or log a whole settings file. It holds personal data of the player.

## Git

- Write commits in [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/) format.
- Start the type, the scope and the description in lowercase. Keep the case of code identifiers and proper nouns.
- For a non-trivial change, write a commit body that explains why.
- Mark a breaking change with `!` and a `BREAKING CHANGE:` footer.
- Author commits as the user alone. Add no agent trailers or links, such as `Co-Authored-By` or a session URL.
- Commit as the plan progresses.
- Before you push, squash related commits into one commit to keep the history clean.
- Push only after the user approves that push. A push is public and starts pipelines.

## Releases

- Version releases with [Semantic Versioning 2.0.0](https://semver.org/).
- Name each release tag with the bare version, such as `1.2.3`. If the repo already uses a tag prefix, such as `v`, keep it.
- When you create a changelog, use [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) format. Keep the format of an existing changelog.
- Release in this order:
  1. Update the version files and the changelog in one commit, such as `chore(release): prepare 1.2.3`.
  2. Push the commit to the default branch.
  3. Wait until the branch pipeline of that commit passes. The tag pipeline runs no checks.
  4. Tag that commit with an annotated tag: `git tag -a 1.2.3 -m "Release 1.2.3" <commit>`. Tag a release candidate as `1.2.3-rc.1`.
  5. Push the tag alone: `git push origin 1.2.3`. The tag pipeline creates the release and publishes any package.
- Push the commit and the tag in separate pushes. Do not use `git push --follow-tags`. One push starts two overlapping pipelines, and a single runner queues the tag pipeline.

## Tests

- Add a test to the repo only when it guards behavior that no existing test covers.
- The test must fail when that behavior breaks. Weigh this before you add each test. A test that cannot fail hides the break that it claims to guard.
- Run throwaway tests freely to check your work.
- Keep throwaway tests out of the repo unless they meet the bar above.

## Validation

- Install `stylua`, `luacheck` and `desktop-file-utils` for `just check`, in addition to the packages of `README.md`.
- Run `just check` before each commit. It changes no file.
- Run `just fmt` to fix the format.
- Run `just reference` after you change the command line, the configuration or a built-in preset. `just check` fails on a stale page.
- Compile a changed ReShade shader in the ReShade version of GAMMA. No tool of the repo checks shaders.

## Docs

- Keep each doc concise and plain. Each sentence must carry information.
- Write only standing rules in `AGENTS.md`. A standing rule changes how an agent does later, unrelated tasks.
- Record a fact about one place or one failure at its source: a code comment, a test, a commit body, an ADR or an issue.
- Generate a reference for options, commands and an API from the code. Write Markdown by hand only for content that no declaration holds. A hand-copied table goes stale.
- Give the reason of a rule in the same list item, when an agent cannot derive it. The reason decides the cases that the rule does not name.
- Write English docs in US English, to the [ASD-STE100](https://www.asd-ste100.org/) writing rules:
  - Give one instruction in each sentence.
  - Write instructions in the imperative and in the active voice.
  - Use one word for one meaning, and one meaning for one word.
  - An instruction has 20 words or fewer. A description has 25 words or fewer.
- Review each sentence over these limits. Split it if it holds more than one instruction or fact.
- Use a numbered list for three or more instructions in a fixed order, also across sentences.
- Write a set of full-sentence items, or of more than five items, as a bullet list. Otherwise, the set can stay in one sentence, even when the sentence is over the limits.
- Write a non-English doc in two passes:
  1. Write an English draft to these rules.
  2. Translate the draft:
     1. Keep its sentence boundaries and one term for each concept.
     2. Keep commands, paths and code unchanged.
     3. Use the natural word order of the target language.
