'use strict';

/*
 * lib/ is packaged into a ServiceNow Script Include, so it must stay ES5. The repo's ESLint
 * setup does not cover this folder, so this test is the enforcement, in two parts:
 *   1. acorn parses every file as ES5, which rejects all newer syntax (arrow functions, let and const,
 *      default parameters, destructuring, for...of, template literals, classes, spread, async).
 *   2. A scan of the code, with comments and strings removed, for built-ins that parse fine
 *      but do not exist in an ES5 runtime (Number.isInteger, Array.prototype.fill, Map, Promise...).
 * Both parts are checked against known-bad snippets below, so the gate cannot quietly go blind.
 */

var test = require('node:test');
var assert = require('node:assert/strict');
var fs = require('node:fs');
var path = require('node:path');
var acorn = require('acorn');

var LIB = path.join(__dirname, '..', 'lib');

function stripCommentsAndStrings(src) {
    var out = '';
    var i = 0;
    var c, n, quote;
    while (i < src.length) {
        c = src.charAt(i);
        n = src.charAt(i + 1);
        if (c === '/' && n === '/') {
            while (i < src.length && src.charAt(i) !== '\n') { i++; }
        } else if (c === '/' && n === '*') {
            i += 2;
            while (i < src.length && !(src.charAt(i) === '*' && src.charAt(i + 1) === '/')) { out += src.charAt(i) === '\n' ? '\n' : ''; i++; }
            i += 2;
        } else if (c === '\'' || c === '"') {
            quote = c;
            i++;
            while (i < src.length && src.charAt(i) !== quote) { i += src.charAt(i) === '\\' ? 2 : 1; }
            i++;
            out += '""';
        } else if (c === '`') {
            out += '`';
            i++;
        } else {
            out += c;
            i++;
        }
    }
    return out;
}

var BUILTINS = [
    [/\b(Map|Set|WeakMap|WeakSet|Symbol|Promise|Proxy|Reflect|BigInt)\b/, 'ES2015+ global'],
    [/\b(Number\.(isInteger|isSafeInteger|isFinite|isNaN|parseFloat|parseInt|EPSILON|MAX_SAFE_INTEGER|MIN_SAFE_INTEGER))\b/, 'ES2015 Number member'],
    [/\bMath\.(trunc|sign|log2|log10|log1p|expm1|cbrt|hypot|imul|fround|clz32|sinh|cosh|tanh|asinh|acosh|atanh)\b/, 'ES2015 Math function'],
    [/\bObject\.(assign|values|entries|fromEntries|is|setPrototypeOf|getOwnPropertySymbols|getOwnPropertyDescriptors)\b/, 'ES2015+ Object function'],
    [/\bArray\.(from|of)\b/, 'ES2015 Array function'],
    [/\bString\.(raw|fromCodePoint)\b/, 'ES2015 String function'],
    [/\.(includes|startsWith|endsWith|padStart|padEnd|repeat|fill|copyWithin|find|findIndex|findLast|findLastIndex|flat|flatMap|at|codePointAt|normalize|matchAll|replaceAll|trimStart|trimEnd)\(/, 'ES2015+ method'],
    [/\b(TextEncoder|TextDecoder|URL|URLSearchParams|Buffer|process)\b/, 'Node host API that a ServiceNow script lacks']
];

function problemsIn(source) {
    var problems = [];
    var code;
    try {
        acorn.parse(source, { ecmaVersion: 5, sourceType: 'script' });
    } catch (e) {
        problems.push('not ES5 syntax: ' + e.message);
    }
    code = stripCommentsAndStrings(source);
    BUILTINS.forEach(function (rule) {
        if (rule[0].test(code)) { problems.push(rule[1]); }
    });
    return problems;
}

fs.readdirSync(LIB).filter(function (f) { return /\.js$/.test(f); }).forEach(function (file) {
    test('lib/' + file + ' uses only ES5', function () {
        /* require() and module.exports stay: the Script Include build resolves them. */
        assert.deepEqual(problemsIn(fs.readFileSync(path.join(LIB, file), 'utf8')), []);
    });
});

test('the gate rejects ES2015+ syntax that a pattern list would miss', function () {
    [
        'function f(a, b = 1) { return a + b; }',
        'var { a, b } = obj;',
        'var [x, y] = list;',
        'for (var v of list) { use(v); }',
        'var f = (a) => a;',
        'var s = `x${y}`;',
        'class A {}',
        'var o = { ...p };',
        'async function g() {}',
        'let q = 1;',
        'const r = 1;',
        'var o = { m() {} };',
        'var o = { [k]: 1 };'
    ].forEach(function (snippet) {
        assert.ok(problemsIn(snippet).some(function (p) { return /not ES5 syntax/.test(p); }), snippet);
    });
});

test('the gate rejects built-ins that parse as ES5 but do not exist in an ES5 runtime', function () {
    [
        'Number.isInteger(1);',
        'list.fill(0);',
        'Array.from(x);',
        'Object.assign({}, a);',
        'Math.trunc(1.5);',
        'new Map();',
        'Promise.resolve();',
        'text.includes("a");',
        'list.find(f);'
    ].forEach(function (snippet) {
        assert.ok(problemsIn(snippet).length > 0, snippet);
    });
});

test('the gate accepts ordinary ES5', function () {
    assert.deepEqual(problemsIn('var x = []; x.forEach(function (v) { return Object.keys({}).indexOf(v); }); JSON.stringify(x);'), []);
});
