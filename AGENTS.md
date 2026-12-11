# Agent notes: Double Bill

## General

- Everything should be written in British English.
- Never read private/secret files such as environment files.

## Commenting

- No top-of-file large comment blocks.
- Docstrings are desirable but can be excluded for simple functions.
- In-function comments are only required for complex or important lines.

## Git rules

Commits should always leave the project in a working, runnable state.

Use Conventional Commit messages in this format:

```git
<type>(<scope>): <summary>
```

- `<type>` and `<summary>` are required.
- `<scope>` is optional. When used, it must refer to the app or feature being worked on within this repo.
- Use the same scope permanently for each app or feature. For example, once a feature is assigned the scope `billing`, all commits related to that feature must use `billing`, rather than changing it to `payments` or `checkout`.
- Summaries must be in present tense, without capitalisation or a trailing period.

Allowed commit types:

- `build`: changes to the build system, infrastructure, or external dependencies
- `ci`: changes to CI configuration files and scripts
- `chore`: changes that do not fit another type
- `docs`: documentation-only changes, including README, docstrings, and comments
- `feat`: new or changed functionality, including its tests
- `fix`: bug fixes, including tests that cover the bug
- `perf`: performance improvements
- `refactor`: code simplification or restructuring that does not change functionality
- `revert`: a commit that undoes a previous commit
- `style`: code formatting or styling changes
- `test`: adding or correcting tests
