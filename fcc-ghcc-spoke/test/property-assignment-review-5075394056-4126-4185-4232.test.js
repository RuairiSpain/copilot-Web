'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var withMock = require('./helpers').withMock;
var property = require('../spikes/property-to-assignment');

function response(body, status) {
    return new Response(JSON.stringify(body), {
        status: status || 200,
        headers: { 'content-type': 'application/json' }
    });
}

async function interceptPropertyValues(body, fn) {
    var originalFetch = global.fetch;
    global.fetch = async function (input, init) {
        var url = new URL(typeof input === 'string' ? input : input.url);
        var method = (init && init.method || (input && input.method) || 'GET').toUpperCase();
        if (method === 'GET' && url.pathname === '/repos/acme/api/properties/values') {
            return response(body);
        }
        return originalFetch(input, init);
    };
    try {
        await fn();
    } finally {
        global.fetch = originalFetch;
    }
}

async function interceptSchema(definitions, fn) {
    var originalFetch = global.fetch;
    var methods = [];
    global.fetch = async function (input, init) {
        var url = new URL(typeof input === 'string' ? input : input.url);
        var method = (init && init.method || (input && input.method) || 'GET').toUpperCase();
        if (url.pathname === '/orgs/acme/properties/schema') {
            methods.push(method);
            return response(definitions);
        }
        return originalFetch(input, init);
    };
    try {
        await fn(methods);
    } finally {
        global.fetch = originalFetch;
    }
}

test('property assignment validates finite non-negative poll timeout before making API calls', async function () {
    var invalid = ['not-a-number', '-1', 'Infinity'];
    var i;
    for (i = 0; i < invalid.length; i++) {
        await withMock({}, async function (mock, env) {
            env.SPIKE_CONFIRM_UNASSIGNED = 'yes';
            env.SPIKE_POLL_SECONDS = invalid[i];
            await assert.rejects(property.run(env), /finite, non-negative number/);
            assert.equal(mock.state.costCenters.length, 0);
            assert.equal(mock.state.calls, 0);
        });
    }
});

test('property assignment aborts when the initial property read fails', async function () {
    await withMock({}, async function (mock, env) {
        env.SPIKE_CONFIRM_UNASSIGNED = 'yes';
        mock.addFault({ status: 503, method: 'GET', pathIncludes: '/properties/values', times: 1 });
        await assert.rejects(property.run(env), /could not safely read the repository property values/);
        assert.equal(mock.state.costCenters.length, 0);
    });
});

test('property assignment refuses missing or duplicate values before mutation', async function () {
    var invalidBodies = [
        { name: 'missing value', body: [{ property_name: 'cost_center' }] },
        { name: 'duplicate values', body: [
            { property_name: 'cost_center', value: 'first' },
            { property_name: 'cost_center', value: 'second' }
        ] },
        { name: 'unsupported JSON value', body: [{ property_name: 'cost_center', value: { nested: true } }] }
    ];
    var i;
    for (i = 0; i < invalidBodies.length; i++) {
        await withMock({}, async function (mock, env) {
            env.SPIKE_CONFIRM_UNASSIGNED = 'yes';
            await interceptPropertyValues(invalidBodies[i].body, async function () {
                await assert.rejects(property.run(env), /property record|duplicate cost_center|unsupported JSON shape/);
            });
            assert.equal(mock.state.costCenters.length, 0, invalidBodies[i].name);
        });
    }
});

test('property assignment reuses a compatible organization schema without changing it', async function () {
    var definition = { property_name: 'cost_center', value_type: 'string', required: true };
    await withMock({}, async function (mock, env) {
        env.SPIKE_CONFIRM_UNASSIGNED = 'yes';
        mock.state.properties.values['acme/api'] = { cost_center: 'previous-value' };
        await interceptSchema([definition], async function (methods) {
            var result = await property.run(env);
            assert.equal(result.verdict, 'rejected');
            assert.equal(result.details.explicitAddWorked, true);
            assert.deepEqual(methods, ['GET']);
        });
        assert.deepEqual(definition, { property_name: 'cost_center', value_type: 'string', required: true });
        assert.equal(mock.state.properties.values['acme/api'].cost_center, 'previous-value');
        assert.equal(mock.state.costCenters.filter(function (c) { return c.state === 'active'; }).length, 0);
    });
});

test('property assignment fails closed when the schema read is refused', async function () {
    await withMock({}, async function (mock, env) {
        env.SPIKE_CONFIRM_UNASSIGNED = 'yes';
        mock.addFault({ status: 404, method: 'GET', pathIncludes: '/properties/schema', times: 1 });
        await assert.rejects(property.run(env), /could not safely read the organization property schema/);
        assert.equal(mock.state.costCenters.length, 0);
    });
});

test('property assignment requires fixture confirmation on loopback too', async function () {
    await withMock({}, async function (mock, env) {
        delete env.SPIKE_CONFIRM_UNASSIGNED;
        await assert.rejects(property.run(env), /SPIKE_CONFIRM_UNASSIGNED=yes is required/);
        assert.equal(mock.state.costCenters.length, 0);
        assert.equal(mock.state.calls, 0);
    });
});

test('property cleanup continues to delete its cost center when property restoration fails', async function () {
    await withMock({}, async function (mock, env) {
        var originalFetch = global.fetch;
        var propertyPatches = 0;
        env.SPIKE_CONFIRM_UNASSIGNED = 'yes';
        global.fetch = async function (input, init) {
            var url = new URL(typeof input === 'string' ? input : input.url);
            var method = (init && init.method || (input && input.method) || 'GET').toUpperCase();
            if (method === 'PATCH' && url.pathname === '/orgs/acme/properties/values') {
                propertyPatches++;
                if (propertyPatches === 2) {
                    return response({ message: 'restore unavailable' }, 503);
                }
            }
            return originalFetch(input, init);
        };
        try {
            var result = await property.run(env);
            assert.equal(result.verdict, 'inconclusive');
            assert.equal(propertyPatches, 2);
            assert.ok(result.steps.some(function (step) {
                return step.note && /cleanup failed: restore the original property value/.test(step.note);
            }));
            assert.equal(mock.state.costCenters.filter(function (c) { return c.state === 'active'; }).length, 0);
        } finally {
            global.fetch = originalFetch;
        }
    });
});
