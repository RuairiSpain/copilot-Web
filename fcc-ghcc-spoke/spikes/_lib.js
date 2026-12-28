'use strict';

/*
 * Shared harness for Phase 0 spikes. Unlike lib/, this runs only in Node and
 * uses async fetch. Every request and response is recorded to
 * findings/<spike>.json (token never recorded) so lib/endpoints.js and the
 * mock server can be corrected from real data.
 */

var fs = require('node:fs');
var path = require('node:path');
var lib = require('../lib');

var paths = lib.endpoints.paths;
var KEPT_HEADERS = ['retry-after', 'link', 'x-github-request-id', 'x-ratelimit-limit', 'x-ratelimit-remaining', 'x-ratelimit-reset', 'x-ratelimit-resource'];
var REAL_API = 'https://api.github.com';
var contexts = new WeakMap();

function createContext(env) {
    var e = env || process.env;
    var token = e.GITHUB_TOKEN;
    var enterprise = e.GITHUB_ENTERPRISE;
    var apiBase = (e.GITHUB_API_BASE || REAL_API).replace(/\/$/, '');
    var apiURL;
    var steps = [];
    var cleanups = [];
    var cleanupFailures = [];
    var credentials = [token];
    var cleaning = false;
    var runId = Date.now().toString(36);

    function safeError(err) {
        var message = err && err.message ? err.message : String(err);
        credentials.forEach(function (credential) {
            if (credential) {
                message = message.split(credential).join('[redacted]');
            }
        });
        return message;
    }

    if (!token || !enterprise) {
        throw new Error('GITHUB_TOKEN and GITHUB_ENTERPRISE are required');
    }
    try {
        apiURL = new URL(apiBase);
    } catch (err) {
        throw new Error('GITHUB_API_BASE must be a valid absolute URL');
    }
    if (apiURL.protocol !== 'https:' && apiURL.protocol !== 'http:') {
        throw new Error('GITHUB_API_BASE must use HTTP or HTTPS');
    }
    if (apiURL.hostname.toLowerCase().replace(/\.$/, '') === 'api.github.com' && e.SPIKE_CONFIRM_THROWAWAY !== 'yes') {
        throw new Error('Refusing to run against api.github.com. Spikes create and delete billing objects. ' +
            'Use a throwaway enterprise and set SPIKE_CONFIRM_THROWAWAY=yes, or point GITHUB_API_BASE at the mock.');
    }

    var ctx = {
        enterprise: enterprise,
        runId: runId,
        steps: steps,

        /* Required spike input, e.g. a team slug that exists in the throwaway enterprise. */
        need: function (name) {
            if (!e[name]) {
                throw new Error(name + ' is required for this spike');
            }
            return e[name];
        },

        optional: function (name, fallback) {
            return e[name] || fallback;
        },

        unique: function (prefix) {
            return 'spike-' + prefix + '-' + runId;
        },

        sleep: function (ms) {
            return new Promise(function (resolve) { setTimeout(resolve, ms); });
        },

        note: function (text) {
            steps.push({ note: text });
        },

        /* opts.token sends the request with a different credential, e.g. a GitHub App installation token. */
        call: async function (step, method, urlPath, body, opts) {
            if (opts && opts.token && credentials.indexOf(opts.token) === -1) {
                credentials.push(opts.token);
            }
            var headers = {
                'Authorization': 'Bearer ' + ((opts && opts.token) || token),
                'Accept': 'application/vnd.github+json',
                'X-GitHub-Api-Version': lib.endpoints.API_VERSION
            };
            var init = { method: method, headers: headers };
            var res;
            if (body !== undefined) {
                headers['Content-Type'] = 'application/json';
                init.body = JSON.stringify(body);
            }
            try {
                res = await fetch(apiBase + urlPath, init);
            } catch (err) {
                var message = safeError(err);
                steps.push({
                    step: step,
                    request: { method: method, path: urlPath, body: body === undefined ? undefined : lib.redact(body) },
                    response: { status: null, headers: {}, body: null },
                    error: message
                });
                if (cleaning) {
                    cleanupFailures.push({ step: step, method: method, path: urlPath, error: message });
                    steps.push({ note: 'cleanup failed: ' + step + ': ' + message });
                }
                throw err;
            }
            var text = await res.text();
            var parsed = text;
            try {
                parsed = text ? JSON.parse(text) : null;
            } catch (err) {
                /* keep raw text */
            }
            var kept = {};
            KEPT_HEADERS.forEach(function (h) {
                if (res.headers.get(h) !== null) {
                    kept[h] = res.headers.get(h);
                }
            });
            var record = {
                step: step,
                request: { method: method, path: urlPath, body: body === undefined ? undefined : lib.redact(body) },
                response: { status: res.status, headers: kept, body: lib.redact(parsed) }
            };
            steps.push(record);
            if (cleaning && res.status >= 300) {
                cleanupFailures.push({ step: step, method: method, path: urlPath, status: res.status });
                steps.push({ note: 'cleanup failed: ' + step + ': HTTP ' + res.status });
            }
            return { status: res.status, ok: res.status < 300, body: parsed, headers: kept };
        },

        /* Creates a cost center and registers its deletion. */
        createCostCenter: async function (name) {
            var r = await ctx.call('create cost center ' + name, 'POST', paths.costCenters(enterprise), { name: name });
            if (!r.ok) {
                throw new Error('could not create cost center: HTTP ' + r.status + ' ' + JSON.stringify(r.body));
            }
            ctx.addCleanup('delete cost center ' + name, function () {
                return ctx.call('cleanup: delete cost center ' + name, 'DELETE', paths.costCenter(enterprise, r.body.id));
            });
            return r.body;
        },

        addCleanup: function (description, fn) {
            cleanups.push({ description: description, fn: fn });
        },

        /* Runs cleanups in reverse order; a failing cleanup is recorded, not thrown. */
        cleanup: async function () {
            var item;
            while (cleanups.length) {
                item = cleanups.pop();
                cleaning = true;
                try {
                    await item.fn();
                } catch (err) {
                    var message = safeError(err);
                    cleanupFailures.push({ description: item.description, error: message });
                    steps.push({ note: 'cleanup failed: ' + item.description + ': ' + message });
                } finally {
                    cleaning = false;
                }
            }
        },

        errorText: safeError,

        /* verdict: accepted, rejected or inconclusive. details: spike-specific facts for the findings file. */
        finish: function (name, verdict, summary, details) {
            var dir = e.SPIKE_FINDINGS_DIR || path.join(__dirname, 'findings');
            var finalVerdict = cleanupFailures.length ? 'inconclusive' : verdict;
            var finalSummary = summary;
            var result = {
                spike: name,
                runAt: new Date().toISOString(),
                apiBase: apiBase,
                enterprise: enterprise,
                verdict: finalVerdict,
                summary: finalSummary,
                details: lib.redact(details || {}),
                cleanupFailures: cleanupFailures.slice(),
                steps: steps
            };
            if (cleanupFailures.length) {
                finalSummary += ' Cleanup was incomplete; see cleanupFailures before using this result.';
                result.summary = finalSummary;
            }
            fs.mkdirSync(dir, { recursive: true });
            fs.writeFileSync(path.join(dir, name + '.json'), JSON.stringify(result, null, 2) + '\n');
            console.log(name + ': ' + finalVerdict + ' - ' + finalSummary);
            return result;
        }
    };
    contexts.set(e, ctx);
    return ctx;
}

/* Runs a spike's run() when the file is executed directly. */
function main(run, env, name) {
    var runEnv = env || process.env;
    var spikeName = name || path.basename(process.argv[1] || 'spike', '.js');
    return Promise.resolve().then(function () {
        return run(runEnv);
    }).catch(async function (err) {
        var ctx = contexts.get(runEnv);
        if (ctx) {
            await ctx.cleanup();
            var message = ctx.errorText(err);
            ctx.finish(spikeName, 'inconclusive', 'Spike failed: ' + message, { error: message });
        } else {
            var messageWithoutContext = err && err.message ? err.message : String(err);
            if (runEnv.GITHUB_TOKEN) {
                messageWithoutContext = messageWithoutContext.split(runEnv.GITHUB_TOKEN).join('[redacted]');
            }
            console.error(messageWithoutContext);
        }
        process.exitCode = 1;
    });
}

module.exports = { createContext: createContext, main: main };
