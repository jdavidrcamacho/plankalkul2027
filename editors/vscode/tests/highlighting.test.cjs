const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test, before } = require('node:test');
const textmate = require('vscode-textmate');
const oniguruma = require('vscode-oniguruma');
const root = path.resolve(__dirname, '../../..');
let grammar;
before(async () => {
  await oniguruma.loadWASM(fs.readFileSync(require.resolve('vscode-oniguruma/release/onig.wasm')));
  const registry = new textmate.Registry({
    onigLib: Promise.resolve({
      createOnigScanner: patterns => new oniguruma.OnigScanner(patterns),
      createOnigString: source => new oniguruma.OnigString(source),
    }),
    loadGrammar: async () => JSON.parse(fs.readFileSync(path.join(__dirname, '../syntaxes/plankalkul.tmLanguage.json'), 'utf8')),
  });
  grammar = await registry.loadGrammar('source.plankalkul');
});
function scope(source, text, expected) {
  const index = source.indexOf(text);
  assert.ok(index >= 0);
  const token = grammar.tokenizeLine(source).tokens.find(t => t.startIndex <= index && t.endIndex > index);
  assert.ok(token.scopes.includes(`${expected}.plankalkul`), `${text}: ${token.scopes}`);
}
test('recognises plans, registers, types, values, and operators', () => {
  scope('PLAN P1.2(V0[:i]) => R0[:i]', 'P1.2', 'entity.name.function');
  scope('FUNC Sum(V0[:i]) => R0[:i]', 'Sum', 'entity.name.function');
  scope('V0[:i] + Z1[:i] => R0[:i]', 'V0', 'variable.parameter.input');
  scope('V0[:i] + Z1[:i] => R0[:i]', 'Z1', 'variable.other.intermediate');
  scope('V0[:i] + Z1[:i] => R0[:i]', 'R0', 'variable.other.result');
  scope('V0[:i]', 'i', 'storage.type');
  scope('V0[:Positive]', 'Positive', 'entity.name.type');
  scope('#t & #f', '#f', 'constant.language.boolean');
  scope('1.25e-3 => Z0[:f]', '1.25e-3', 'constant.numeric');
  scope('1 => R0[:i]', '=>', 'keyword.operator');
});
test('all reserved words are highlighted, with case-sensitive boundaries', () => {
  const source = fs.readFileSync(path.join(root, 'plankalkul/keywords.py'), 'utf8');
  for (const [, word] of source.matchAll(/"([A-Z][A-Z_0-9]*)"/g)) {
    const tokens = grammar.tokenizeLine(word).tokens;
    assert.ok(tokens[0].scopes.some(s => /^(keyword|support)\./.test(s)), word);
  }
  for (const word of ['display', 'W10', 'DISPLAY_extra', 'V0extra']) {
    const scopes = grammar.tokenizeLine(word).tokens.flatMap(t => t.scopes);
    assert.ok(!scopes.some(s => /^(keyword|support|variable)\./.test(s)), word);
  }
});
test('strings protect comment markers and escaped quotes; comments protect code', () => {
  scope("DISPLAY('V0 // FIN \\' still text')", 'FIN', 'string.quoted.single');
  scope("DISPLAY('a\\n')", '\\n', 'constant.character.escape');
  scope("DISPLAY('a\\q')", '\\q', 'invalid.illegal.escape');
  scope("// DISPLAY('text') => V0", 'DISPLAY', 'comment.line.double-slash');
  const first = grammar.tokenizeLine("'unfinished");
  const next = grammar.tokenizeLine('FIN', first.ruleStack);
  assert.ok(next.tokens[0].scopes.includes('keyword.control.plankalkul'));
});
function* files(directory) {
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) yield* files(full);
    else if (entry.name.endsWith('.plkk')) yield full;
  }
}
test('tokenises repository examples and bundled programs without spilling state', () => {
  let count = 0;
  for (const directory of ['examples', 'plankalkul/resources']) {
    for (const file of files(path.join(root, directory))) {
      let stack = textmate.INITIAL;
      for (const line of fs.readFileSync(file, 'utf8').split(/\r?\n/)) {
        const result = grammar.tokenizeLine(line, stack);
        assert.ok(!result.stoppedEarly, file);
        stack = result.ruleStack;
      }
      const next = grammar.tokenizeLine('FIN', stack);
      assert.ok(next.tokens[0].scopes.includes('keyword.control.plankalkul'), file);
      count++;
    }
  }
  assert.ok(count > 0);
  console.log(`Checked ${count} .plkk files`);
});
test('manifest connects the file extension, grammar, and editing configuration', () => {
  const base = path.join(__dirname, '..');
  const manifest = JSON.parse(fs.readFileSync(path.join(base, 'package.json'), 'utf8'));
  const language = manifest.contributes.languages[0];
  assert.deepEqual(language.extensions, ['.plkk']);
  const contribution = manifest.contributes.grammars[0];
  assert.equal(contribution.language, language.id);
  const definition = JSON.parse(fs.readFileSync(path.join(base, contribution.path), 'utf8'));
  assert.equal(definition.scopeName, contribution.scopeName);
  const config = JSON.parse(fs.readFileSync(path.join(base, language.configuration), 'utf8'));
  assert.equal(config.comments.lineComment, '//');
  assert.deepEqual(config.brackets, [['{', '}'], ['[', ']'], ['(', ')']]);
  assert.ok(config.autoClosingPairs.every(pair => pair.notIn.includes('string') && pair.notIn.includes('comment')));
});
test('register colours distinguish roles without colouring strings or comments', () => {
  const settings = JSON.parse(fs.readFileSync(path.join(root, '.vscode/settings.json'), 'utf8'));
  const rules = settings['editor.tokenColorCustomizations'].textMateRules;
  const colours = new Set();
  for (const register of ['V0', 'Z12', 'R3']) {
    const tokens = grammar.tokenizeLine(register).tokens;
    const matches = rules.filter(rule => tokens[0].scopes.includes(rule.scope));
    assert.equal(matches.length, 1, register);
    colours.add(matches[0].settings.foreground);
  }
  assert.equal(colours.size, 3);
  for (const line of ["'V0 Z12 R3'", '// V0 Z12 R3']) {
    for (const token of grammar.tokenizeLine(line).tokens) {
      assert.ok(!rules.some(rule => token.scopes.includes(rule.scope)));
    }
  }
});

test('constant declarations omit parentheses', () => {
  scope('CONS Pi => R0[:f]', 'Pi', 'entity.name.constant');
  scope('MAIN Run() => R0[:f]', 'MAIN', 'keyword.declaration');
});

test('Unicode aliases are operators outside strings and comments', () => {
  for (const alias of '⇒→≤≥≠∧∨¬×÷−∈') scope(alias, alias, 'keyword.operator');
  scope("'⇒'", '⇒', 'string.quoted.single');
  scope('// ≤', '≤', 'comment.line.double-slash');
});
