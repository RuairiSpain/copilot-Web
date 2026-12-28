'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var fs = require('node:fs');
var path = require('node:path');
var harness = require('../spikes/_lib');

function findingsDir() {
    return fs.mkdtempSync(path.join(__dirname, '.spikes-lib-findings-'));
}

function response(status, body) {
    return {
        status: status,
        headers: { get: function () { return null; } },
        text: async function () { return JSON.stringify(body || {}); }
    };
}

function environment(dir) {
    return {
        GITHUB_TOKEN: 'test-token-must-not-leak',
        GITHUB_ENTERPRISE: 'acme',
        GITHUB_API_BASE: 'http://mock.invalid',
        SPIKE_FINDINGS_DIR: dir
    };
}

test('throwaway guard recognizes alternate spellings of the live API host', function () {
    [
        'https://api.github.com:443',
        'https://API.GITHUB.COM.',
        'http://api.github.com'
    ].forEach(function (apiBase) {
        assert.throws(function () {
            harness.createContext({
                GITHUB_TOKEN: 'token',
                GITHUB_ENTERPRISE: 'acme',
                GITHUB_API_BASE: apiBase
            });
        }, /Refusing to run against api\.github\.com/);
    });
});

test('finish redacts details before persisting the finding', function () {
    var dir = findingsDir();
    try {
        var ctx = harness.createContext(environment(dir));
        var result = ctx.finish('details-redaction', 'accepted', 'probe completed', {
            token: 'test-token-must-not-leak',
            sample: [{ authorization: 'also-secret', value: 'retained' }]
        });
        var saved = fs.readFileSync(path.join(dir, 'details-redaction.json'), 'utf8');

        assert.equal(result.details.token, '[redacted]');
        assert.equal(result.details.sample[0].authorization, '[redacted]');
        assert.equal(result.details.sample[0].value, 'retained');
        assert.equal(saved.includes('test-token-must-not-leak'), false);
        assert.equal(saved.includes('also-secret'), false);
    } finally {
        fs.rmSync(dir, { recursive: true, force: true });
    }
});

test('cleanup HTTP failures are recorded and make the result inconclusive', async function () {
    var dir = findingsDir();
    var previousFetch = global.fetch;
    try {
        global.fetch = async function () { return response(403, { message: 'forbidden' }); };
        var ctx = harness.createContext(environment(dir));
        ctx.addCleanup('delete probe object', async function () {
            await ctx.call('cleanup: delete probe object', 'DELETE', '/probe');
            await ctx.call('cleanup: restore setting', 'PATCH', '/setting', { enabled: false });
        });

        await ctx.cleanup();
        var result = ctx.finish('cleanup-http', 'accepted', 'probe completed', {});

        assert.equal(result.verdict, 'inconclusive');
        assert.match(result.summary, /Cleanup was incomplete/);
        assert.deepEqual(result.cleanupFailures.map(function (failure) { return failure.status; }), [403, 403]);
        assert.equal(result.steps.filter(function (step) { return /^cleanup failed:/.test(step.note || ''); }).length, 2);
    } finally {
        global.fetch = previousFetch;
        fs.rmSync(dir, { recursive: true, force: true });
    }
});

test('main writes failed-run and cleanup evidence without raw credential-bearing errors', async function () {
    var dir = findingsDir();
    var previousFetch = global.fetch;
    var previousExitCode = process.exitCode;
    try {
        global.fetch = async function () { return response(503, { message: 'temporarily unavailable' }); };
        var env = environment(dir);
        await harness.main(async function (runEnv) {
            var ctx = harness.createContext(runEnv);
            ctx.note('probe request completed before failure');
            ctx.addCleanup('delete probe object', async function () {
                await ctx.call('cleanup: delete probe object', 'DELETE', '/probe');
            });
            ctx.addCleanup('restore setting', async function () {
                throw new Error('restore failed with test-token-must-not-leak');
            });
            throw new Error('probe failed with test-token-must-not-leak');
        }, env, 'failed-run');

        var saved = fs.readFileSync(path.join(dir, 'failed-run.json'), 'utf8');
        var result = JSON.parse(saved);
        assert.equal(result.verdict, 'inconclusive');
        assert.match(result.summary, /probe failed with \[redacted\]/);
        assert.ok(result.steps.some(function (step) { return step.note === 'probe request completed before failure'; }));
        assert.ok(result.steps.some(function (step) { return step.response && step.response.status === 503; }));
        assert.ok(result.cleanupFailures.some(function (failure) { return /restore failed with \[redacted\]/.test(failure.error); }));
        assert.equal(saved.includes('test-token-must-not-leak'), false);
        assert.equal(result.cleanupFailures.length, 2);
    } finally {
        global.fetch = previousFetch;
        process.exitCode = previousExitCode;
        fs.rmSync(dir, { recursive: true, force: true });
    }
});
