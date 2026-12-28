'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var f = require('./plan-fixtures');

test('invalid planning dates fail closed without generating operations', function () {
    [undefined, 'not-a-date', '2026-02-29', '2026-1-01'].forEach(function (today) {
        var plan = lib.plan(f.desired(), f.observedEmpty(), f.policy(), today);
        assert.equal(plan.blocked, true);
        assert.deepEqual(f.codes(plan.errors), ['today_invalid']);
        assert.deepEqual(plan.operations, []);
        assert.throws(function () { lib.apply(plan, {}, { requestNumber: 'R' }); });
    });
    assert.equal(lib.plan(f.desired(), f.observedEmpty(), f.policy(), '2028-02-29').blocked, false);
});

test('direct review dates must be real dates', function () {
    ['never', '2026-02-29', '2026-13-01'].forEach(function (date) {
        var d = f.desired();
        d.users[2].reviewDate = date;
        var p = lib.plan(d, f.observedEmpty(), f.policy(), f.TODAY);
        assert.ok(f.codes(p.errors).indexOf('direct_assignment_review_date_invalid') !== -1);
    });
    var valid = f.desired();
    valid.users[2].reviewDate = '2028-02-29';
    assert.equal(lib.plan(valid, f.observedEmpty(), f.policy(), f.TODAY).blocked, false);
});

test('non-finite budget amounts block planning', function () {
    [Infinity, -Infinity, NaN].forEach(function (amount) {
        var d = f.desired();
        d.budgets[0].amount = amount;
        var p = lib.plan(d, f.observedEmpty(), f.policy(), f.TODAY);
        assert.equal(p.blocked, true);
        assert.ok(f.codes(p.errors).indexOf('budget_amount_invalid') !== -1);
    });
});
