# Plankalkül for VS Code

Syntax highlighting for Plankalkul templates (`.plkk` files).
`CONS`, `FUNC`, `PLAN`, and `MAIN` define constant plans, public plans, private plans,
and main functions respectively.
Recognises keywords, plans, V/Z/R registers, types, operators, numbers,
booleans, single-quoted strings, escapes, and `//` comments. Unicode operator
aliases receive the same highlighting as ASCII. Interpreter tooling is
documented in [the English manual](https://github.com/jdavidrcamacho/plankalkul2027/blob/main/documentation/Plankalkul-manual.pdf). The Python
distribution is `Plankalkul2027`; the editor extension identity is unchanged.
Colours follow your editor theme. This repository also provides workspace
settings for distinct register colours: blue inputs (`V`), amber intermediate
values (`Z`), and green results (`R`). These colours are intended for dark themes.

Each role has a separate TextMate scope: `variable.parameter.input.plankalkul`,
`variable.other.intermediate.plankalkul`, and `variable.other.result.plankalkul`.
To use the same colours in another workspace, copy the
`editor.tokenColorCustomizations` entry from the repository
`.vscode/settings.json` into that workspace or your user settings. Merge its
`textMateRules` with any existing rules. Adjust the colours for your theme as
needed; these rules affect only Plankalkül registers.

Includes bracket matching and closing for `()`, `[]`, and `{}`, single-quote
closing, and line-comment toggling. Angle brackets are excluded from automatic
pairing because `<` and `>` also serve as comparison operators.

## Build and install locally

With Node.js 22 or newer and npm installed, run from the repository root:

```console
cd editors/vscode
npm ci
npm test
npm run package
code --install-extension plankalkul-0.1.1.vsix
```

Alternatively, select **Extensions: Install from VSIX...** in VS Code's
Command Palette and select the generated file. Open a `.plkk` file; its language
mode should show **Plankalkül**. If needed, run **Developer: Reload Window**.
No Marketplace account is required. The publisher `plankalkul-local` is a local
package identifier. The extension version is independent of the interpreter.

## Verify in the editor

Open `examples/basics/factorial.plkk` and a program containing strings and imports.
Check keyword and register colours, matching brackets, automatic quote closing,
and **Toggle Line Comment**. Use **Developer: Inspect Editor Tokens and Scopes**
to inspect categories independently of the active theme.

## Development and limitations

Run `npm test` after changing `syntaxes/plankalkul.tmLanguage.json`.
Tests use VS Code's TextMate engine and Oniguruma regex engine, check representative
scopes and every reserved keyword, and tokenise all repository examples and bundled
programs. Keep rules aligned with `plankalkul/lexer.py`, `keywords.py`, and
`grammar.ebnf`.

Highlighting is lexical: it does not validate programs, resolve imported aliases,
or provide completion or navigation. Capitalised names are treated as types unless
they are keywords or appear as plan calls/signatures. Numeric bit-vector types
such as `8.0` share the numeric scope with floating-point literals. Incomplete
single-quoted strings stop highlighting at the line end, matching the language's
single-line string syntax.

Implementation references: [TextMate highlighting](https://code.visualstudio.com/api/language-extensions/syntax-highlight-guide)
and [VSIX packaging](https://code.visualstudio.com/api/working-with-extensions/publishing-extension).
