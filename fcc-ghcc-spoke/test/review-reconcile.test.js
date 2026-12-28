'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var reconcileRecords = require('../lib/reconcile').reconcileRecords;

test('reconciliation creates only the first detected item for each key', function () {
    var first = { key: 'drift:budget', value: 'first' };
    var duplicate = { key: 'drift:budget', value: 'duplicate' };
    var distinct = { key: 'drift:repository', value: 'distinct' };

    var result = reconcileRecords([first, duplicate, distinct], [], ['open'], ['open']);

    assert.deepEqual(result.create, [first, distinct]);
    assert.deepEqual(result.unchanged, []);
    assert.deepEqual(result.resolve, []);
});

test('reconciliation deduplicates unchanged items and resolves absent open keys', function () {
    var first = { key: 'anomaly:threshold', value: 'first' };
    var duplicate = { key: 'anomaly:threshold', value: 'duplicate' };

    var result = reconcileRecords(
        [first, duplicate],
        [
            { key: 'anomaly:threshold', state: 'open' },
            { key: 'anomaly:threshold', state: 'open' },
            { key: 'anomaly:gone', state: 'open' }
        ],
        ['open'],
        ['open']
    );

    assert.deepEqual(result.create, []);
    assert.deepEqual(result.unchanged, [first]);
    assert.deepEqual(result.resolve, ['anomaly:gone']);
});

test('reconciliation treats prototype-named keys as ordinary keys', function () {
    var detected = [
        { key: '__proto__' },
        { key: 'constructor' },
        { key: '__proto__' }
    ];

    var result = reconcileRecords(detected, [], ['open'], ['open']);

    assert.deepEqual(result.create, [detected[0], detected[1]]);
    assert.deepEqual(result.unchanged, []);
    assert.deepEqual(result.resolve, []);
});
