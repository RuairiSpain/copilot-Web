'use strict';

var errors = require('./errors');

var RETRYABLE_STATUS = { 429: true, 502: true, 503: true, 504: true };

function num(v) {
    var n = parseInt(v, 10);
    return isNaN(n) ? null : n;
}

/* Milliseconds the server asked us to wait, or null when it did not say. */
function serverDelayMs(resp, nowMs) {
    var h = resp.headers || {};
    var retryAfter = num(h['retry-after']);
    if (retryAfter !== null) {
        return retryAfter * 1000;
    }
    var reset = num(h['x-ratelimit-reset']);
    if (reset !== null && h['x-ratelimit-remaining'] === '0') {
        return Math.max(0, reset * 1000 - nowMs);
    }
    return null;
}

function shouldRetry(resp) {
    return RETRYABLE_STATUS[resp.status] === true || errors.isRateLimited(resp);
}

/*
 * Sends a request through the transport with exponential backoff.
 *
 * opts: maxAttempts, baseDelayMs, maxDelayMs, sleep(ms), now(), onThrottle(info)
 * Returns the final response (which may still be an error status; the caller
 * maps it). Throws THROTTLED immediately when the server asks for a wait
 * longer than maxDelayMs, so sync jobs can pause instead of blocking.
 */
function send(transport, req, opts) {
    var attempt = 0;
    var resp;
    while (true) {
        attempt++;
        resp = transport(req);
        var method = req && req.method ? String(req.method).toUpperCase() : '';
        var ambiguousPostFailure = method === 'POST' &&
            (resp.status === 502 || resp.status === 503 || resp.status === 504);
        if (resp.status < 400 || !shouldRetry(resp) || ambiguousPostFailure) {
            return { response: resp, attempts: attempt };
        }
        var wait = serverDelayMs(resp, opts.now());
        if (wait !== null && wait > opts.maxDelayMs) {
            throwThrottled(resp, wait, attempt, opts);
        }
        if (attempt >= opts.maxAttempts) {
            if (errors.isRateLimited(resp)) {
                throwThrottled(resp, wait, attempt, opts);
            }
            return { response: resp, attempts: attempt };
        }
        if (wait === null) {
            wait = Math.min(opts.maxDelayMs, opts.baseDelayMs * Math.pow(2, attempt - 1));
        }
        if (typeof opts.sleep !== 'function') {
            throw new errors.GHCCError(errors.KINDS.PRECONDITION, 'a synchronous sleep function is required to retry', {
                status: resp.status,
                body: resp.body
            });
        }
        var sleepResult = opts.sleep(wait);
        var sleepThen = sleepResult && (typeof sleepResult === 'object' || typeof sleepResult === 'function') ?
            sleepResult.then : null;
        if (typeof sleepThen === 'function') {
            try {
                sleepThen.call(sleepResult, null, function () {});
            } catch (e) {
                /* The adapter is invalid either way; do not proceed asynchronously. */
            }
            throw new errors.GHCCError(errors.KINDS.PRECONDITION, 'the sleep function must complete synchronously', {
                status: resp.status,
                body: resp.body
            });
        }
    }
}

function throwThrottled(resp, waitMs, attempt, opts) {
    var info = { status: resp.status, retryAfterMs: waitMs, attempts: attempt };
    if (opts.onThrottle) {
        opts.onThrottle(info);
    }
    throw new errors.GHCCError(errors.KINDS.THROTTLED, 'GitHub throttled the request (HTTP ' + resp.status + ')', {
        status: resp.status,
        body: resp.body,
        retryAfterMs: waitMs,
        attempts: attempt
    });
}

module.exports = {
    send: send,
    shouldRetry: shouldRetry,
    serverDelayMs: serverDelayMs
};
