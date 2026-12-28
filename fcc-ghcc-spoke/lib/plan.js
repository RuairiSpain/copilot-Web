'use strict';

var util = require('./util');
var budgetmap = require('./budgetmap');
var resolveMod = require('./resolve');
var validateMod = require('./validate');

var lower = util.lower;
var key = util.key;

var KIND_ORDER = ['create_cost_center', 'add_resources', 'move_resources', 'remove_resources',
    'create_budget', 'update_budget', 'delete_budget', 'delete_cost_center'];

/* Policy fields mirror the `policy` table of PRD v0.3. Anything left out is not enforced, except the defaults here. */
function withDefaults(policy) {
    var p = policy || {};
    return {
        maxCostCenters: p.maxCostCenters !== undefined ? p.maxCostCenters : 1000,
        teamsSupported: p.teamsSupported !== undefined ? p.teamsSupported : true,
        allowLicensedUnallocated: p.allowLicensedUnallocated === true,
        overrideCapByRole: p.overrideCapByRole || {},
        defaultOverrideCap: p.defaultOverrideCap,
        totalOverrideCap: p.totalOverrideCap,
        secondApproverThreshold: p.secondApproverThreshold,
        budgetScopeMap: p.budgetScopeMap
    };
}

function listResources(resources, withFrom) {
    var shown = resources.slice(0, 5).map(function (r) {
        return r.type + ' ' + r.name + (withFrom ? ' (from "' + r.from + '")' : '');
    });
    return shown.join(', ') + (resources.length > 5 ? ' and ' + (resources.length - 5) + ' more' : '');
}

function describeBudget(mapped) {
    var target = mapped.user ? 'user ' + mapped.user : (mapped.budget_entity_name ? mapped.budget_scope + ' "' + mapped.budget_entity_name + '"' : mapped.budget_scope);
    return target + ' at ' + util.money(mapped.budget_amount) + ', stop usage ' + (mapped.prevent_further_usage ? 'on' : 'off');
}

function indexCenters(desired, observed) {
    var approved = Object.create(null);
    var retired = Object.create(null);
    var observedActive = Object.create(null);
    var known = Object.create(null);
<<<<<<< HEAD
=======
    var duplicateObservedNames = [];
    var observedNameCounts = Object.create(null);
>>>>>>> origin/claude/servicenow-ghcc-plan-engine
    (desired.costCenters || []).forEach(function (c) {
        var s = util.stateOf(c);
        if (s === 'approved') { approved[lower(c.name)] = c; }
        if (s === 'retired') { retired[lower(c.name)] = c; }
    });
    (observed.costCenters || []).forEach(function (c) {
        if (c.state === undefined || c.state === 'active') {
            var n = lower(c.name);
            if (observedActive[n]) {
                if (observedNameCounts[n] === 1) {
                    duplicateObservedNames.push(n);
                }
                observedNameCounts[n]++;
            } else {
                observedActive[n] = c;
                observedNameCounts[n] = 1;
            }
        }
    });
    Object.keys(approved).forEach(function (n) { known[n] = true; });
    Object.keys(observedActive).forEach(function (n) { known[n] = true; });
    return { approved: approved, retired: retired, observedActive: observedActive, known: known, duplicateObservedNames: duplicateObservedNames };
}

function displayName(centers, lowerName) {
    return (centers.approved[lowerName] || centers.observedActive[lowerName] || centers.retired[lowerName]).name;
}

/*
 * Builds a plan: what to create, update, move or delete on GitHub so that the
 * observed state matches the desired state. Pure: no clock, no network.
 *
 *   desired   { orgs, costCenters, fundingTeams, teamMembers, users, repos, budgets, moves }
 *   observed  { costCenters: [{ id, name, state, resources: [{ type, name }] }], budgets: [...] }
 *   policy    see withDefaults
 *   today     'YYYY-MM-DD'; overrides expiring on or before today are planned for deletion
 *
 * Returns { operations, errors, warnings, blocked, summary }. When blocked is true
 * the operations show what would happen, but apply() refuses to run them.
 */
function plan(desired, observed, policyIn, today) {
    if (!util.validDate(today)) {
        return {
            operations: [],
            errors: [util.issue('today_invalid', 'The planning date must be a real date in YYYY-MM-DD format', null)],
            warnings: [],
            blocked: true,
            summary: KIND_ORDER.reduce(function (acc, kind) { acc[kind] = 0; return acc; }, {})
        };
    }
    var policy = withDefaults(policyIn);
    var centers = indexCenters(desired, observed);
    var resolution = resolveMod.resolve(desired, policy, centers.observedActive);
    var duplicateErrors = [];
    if (centers.duplicateObservedNames && centers.duplicateObservedNames.length) {
        duplicateErrors.push(util.issue('duplicate_observed_cost_center_names',
            'Observed active cost centers have duplicate names that differ only by case: ' +
            util.sortBy(centers.duplicateObservedNames, function (n) { return n; }).join(', '),
            'CostCenter'));
    }
    var check = validateMod.validate(desired, observed, policy, resolution, {
        today: today, known: centers.known, approved: centers.approved, retired: centers.retired, observedActive: centers.observedActive
    });
    var errors = duplicateErrors.concat(resolution.errors, check.errors);
    var warnings = resolution.warnings.concat(check.warnings);
    if (duplicateErrors.length) {
        return {
            operations: [],
            errors: errors,
            warnings: warnings,
            blocked: true,
            summary: KIND_ORDER.reduce(function (acc, kind) { acc[kind] = 0; return acc; }, {})
        };
    }
    var ops = [];
<<<<<<< HEAD
    var location = {};
    var assigned = {};
    var adds = Object.create(null);
    var moves = Object.create(null);
    var removes = Object.create(null);
    var outgoingApproved = Object.create(null);
    var observedBudgets = {};
    var ambiguousBudgets = {};
    var seenBudget = {};
=======
    var location = Object.create(null);
    var assigned = Object.create(null);
    var adds = Object.create(null);
    var moves = Object.create(null);
    var removes = Object.create(null);
    var removedResourceKeys = Object.create(null);
    var outgoingApproved = Object.create(null);
    var observedBudgets = Object.create(null);
    var ambiguousBudgets = Object.create(null);
    var seenBudget = Object.create(null);
>>>>>>> origin/claude/servicenow-ghcc-plan-engine

    /* Create approved cost centers that GitHub does not have yet. */
    util.sortBy(Object.keys(centers.approved), function (n) { return n; }).forEach(function (n) {
        if (!centers.observedActive[n]) {
            ops.push({ kind: 'create_cost_center', costCenter: centers.approved[n].name, description: 'Create cost center "' + centers.approved[n].name + '"' });
        }
    });

    /* Where each resource is today. */
    Object.keys(centers.observedActive).forEach(function (n) {
        (centers.observedActive[n].resources || []).forEach(function (r) {
            location[key(r.type, r.name)] = n;
        });
    });

    /* Resources: add what is missing, move what sits in another cost center (needs approval, R5). */
    var assignmentTargets = Object.create(null);
    var assignmentList = [];
    var conflictingAssignments = Object.create(null);
    resolution.assignments.forEach(function (a) {
        var k = key(a.type, a.name);
        var target = lower(a.costCenter);
        var existing = assignmentTargets[k];
        if (existing !== undefined && existing !== target) {
            conflictingAssignments[k] = true;
            errors.push(util.issue('conflicting_resource_assignment',
                a.type + ' ' + a.name + ' resolves to conflicting cost centers',
                a.type + ':' + a.name));
            return;
        }
        if (existing === undefined) {
            assignmentTargets[k] = target;
            assignmentList.push(a);
        }
    });
    Object.keys(resolution.userCenter || {}).forEach(function (login) {
        var targetName = resolution.userCenter[login];
        if (!targetName) {
            return;
        }
        var k = key('User', login);
        var observedLocation = location[k];
        if (observedLocation === undefined) {
            return;
        }
        var target = lower(targetName);
        var existing = assignmentTargets[k];
        if (existing !== undefined && existing !== target) {
            conflictingAssignments[k] = true;
            errors.push(util.issue('conflicting_resource_assignment',
                'User ' + login + ' resolves to conflicting cost centers',
                'User:' + login));
            return;
        }
        if (existing === undefined) {
            assignmentTargets[k] = target;
            assignmentList.push({ type: 'User', name: login, costCenter: targetName, source: 'resolved' });
        }
    });

    assignmentList.forEach(function (a) {
        var target = lower(a.costCenter);
        var k = key(a.type, a.name);
        var from, approved;
        if (conflictingAssignments[k]) {
            assigned[k] = true;
            return;
        }
        assigned[k] = true;
        if (!centers.known[target] || centers.retired[target]) {
            return;
        }
        from = location[k];
        if (from === undefined) {
            adds[target] = adds[target] || [];
            adds[target].push({ type: a.type, name: a.name });
        } else if (from !== target) {
            approved = (desired.moves || []).some(function (m) {
                return key(m.type, m.name) === k && lower(m.to) === target && m.from !== undefined && lower(m.from) === from &&
                    m.approvals && m.approvals.from === true && m.approvals.to === true;
            });
            if (approved) {
                moves[target] = moves[target] || [];
                moves[target].push({ type: a.type, name: a.name, from: centers.observedActive[from].name });
                outgoingApproved[k] = true;
            } else {
                errors.push(util.issue('move_not_approved',
                    a.type + ' ' + a.name + ' is in "' + centers.observedActive[from].name + '" and would move to "' + displayName(centers, target) +
                    '"; a move needs approval from both cost center managers', a.type + ':' + a.name));
            }
        }
    });

    util.sortBy(Object.keys(adds), function (n) { return n; }).forEach(function (n) {
        var list = util.sortBy(adds[n], function (r) { return key(r.type, r.name); });
        ops.push({ kind: 'add_resources', costCenter: displayName(centers, n), resources: list,
            description: 'Add ' + list.length + ' resource' + (list.length === 1 ? '' : 's') + ' to "' + displayName(centers, n) + '": ' + listResources(list) });
    });
    util.sortBy(Object.keys(moves), function (n) { return n; }).forEach(function (n) {
        var list = util.sortBy(moves[n], function (r) { return key(r.type, r.name); });
        ops.push({ kind: 'move_resources', costCenter: displayName(centers, n), resources: list,
            description: 'Move ' + list.length + ' resource' + (list.length === 1 ? '' : 's') + ' into "' + displayName(centers, n) + '": ' + listResources(list, true) });
    });

    /* Remove resources from managed cost centers when nothing desires them anywhere. */
    util.sortBy(Object.keys(centers.approved).concat(Object.keys(centers.retired)), function (n) { return n; }).forEach(function (n) {
        var obs = centers.observedActive[n];
        var center = centers.approved[n] || centers.retired[n];
        var extra;
        if (!obs || center.managed !== true) {
            return;
        }
        extra = (obs.resources || []).filter(function (r) {
            return !assigned[key(r.type, r.name)] && resolution.implicitFallback[key(r.type, r.name)] !== n;
        })
            .map(function (r) { return { type: r.type, name: r.name }; });
        if (extra.length) {
            extra = util.sortBy(extra, function (r) { return key(r.type, r.name); });
            removes[n] = extra;
        }
    });
    util.sortBy(Object.keys(removes), function (n) { return n; }).forEach(function (n) {
        ops.push({ kind: 'remove_resources', costCenter: displayName(centers, n), resources: removes[n],
            description: 'Remove ' + removes[n].length + ' resource' + (removes[n].length === 1 ? '' : 's') + ' from "' + displayName(centers, n) + '": ' + listResources(removes[n]) });
        removedResourceKeys[n] = Object.create(null);
        removes[n].forEach(function (r) {
            removedResourceKeys[n][key(r.type, r.name)] = true;
        });
    });

    /* Budgets. */
    (observed.budgets || []).forEach(function (b) {
        var observedId = budgetmap.identityOfObserved(b);
        observedBudgets[observedId] = observedBudgets[observedId] || [];
        observedBudgets[observedId].push(b);
    });
    Object.keys(observedBudgets).forEach(function (observedId) {
        if (observedBudgets[observedId].length > 1) {
            ambiguousBudgets[observedId] = true;
        }
    });
    var desiredBudgets = util.sortBy(desired.budgets || [], function (b) {
        var s = util.stateOf(b);
        var mapped = budgetmap.toGithub(b, policy.budgetScopeMap);
        var expired = b.scope === 'override' && b.expiry && b.expiry <= today;
        if (s !== 'draft' && s !== 'retired' && !expired) {
            return '0-' + budgetmap.identityOfMapped(mapped);
        }
        return '1-' + budgetmap.identityOfMapped(mapped);
    });
    desiredBudgets.forEach(function (b) {
        var s = util.stateOf(b);
        var mapped, id, obs, expired, entityKnown;
        if (s === 'draft') {
            return;
        }
        mapped = budgetmap.toGithub(b, policy.budgetScopeMap);
        if (!mapped.budget_scope) {
            return;
        }
        id = budgetmap.identityOfMapped(mapped);
        obs = observedBudgets[id] && observedBudgets[id].length === 1 ? observedBudgets[id][0] : undefined;
        expired = b.scope === 'override' && b.expiry && b.expiry <= today;
        if (seenBudget[id]) {
            return;
        }
        seenBudget[id] = true;
        if (ambiguousBudgets[id]) {
            if (!ambiguousBudgets[id + ':reported']) {
                ambiguousBudgets[id + ':reported'] = true;
                errors.push(util.issue('ambiguous_budget_identity',
                    'More than one observed budget matches scope, entity and user for this target; budget type or product identity must be disambiguated',
                    'Budget:' + b.scope + ':' + (b.entity || b.user || 'all')));
            }
            return;
        }
        if (s === 'retired' || expired) {
            if (obs) {
                ops.push({ kind: 'delete_budget', githubId: obs.id, reason: expired ? 'expired' : 'retired', budget: mapped,
                    description: 'Delete ' + (expired ? 'expired ' : '') + 'budget: ' + describeBudget(mapped) });
            }
            return;
        }
        entityKnown = !budgetmap.COST_CENTER_SCOPES[b.scope] || centers.known[lower(b.entity)];
        if (!entityKnown) {
            return;
        }
        if (!obs) {
            ops.push({ kind: 'create_budget', budget: mapped, description: 'Create budget: ' + describeBudget(mapped) });
        } else if (obs.budget_amount !== mapped.budget_amount || obs.prevent_further_usage !== mapped.prevent_further_usage) {
            ops.push({ kind: 'update_budget', githubId: obs.id, budget: mapped,
                changes: { budget_amount: mapped.budget_amount, prevent_further_usage: mapped.prevent_further_usage },
                description: 'Change budget ' + (mapped.user ? 'for user ' + mapped.user : mapped.budget_scope + (mapped.budget_entity_name ? ' "' + mapped.budget_entity_name + '"' : '')) +
                    ' from ' + util.money(obs.budget_amount) + ' (stop usage ' + (obs.prevent_further_usage ? 'on' : 'off') + ') to ' + describeBudget(mapped).replace(/^.* at /, '') });
        }
    });

    /* Retire cost centers last, after their resources and budgets are handled. */
    var deletedBudgetIds = Object.create(null);
    ops.forEach(function (operation) {
        if (operation.kind === 'delete_budget' && operation.githubId !== undefined && operation.githubId !== null) {
            deletedBudgetIds[typeof operation.githubId + ':' + operation.githubId] = true;
        }
    });
    util.sortBy(Object.keys(centers.retired), function (n) { return n; }).forEach(function (n) {
        var obs = centers.observedActive[n];
        var center = centers.retired[n];
        var clearToRetire = true;
        var costCenterScopes = Object.create(null);
        var costCenterMapped = budgetmap.toGithub({ scope: 'cost_center', entity: center.name }, policy.budgetScopeMap);
        var costCenterUserMapped = budgetmap.toGithub({ scope: 'cost_center_user', entity: center.name }, policy.budgetScopeMap);
        costCenterScopes[budgetmap.DEFAULT_SCOPE_MAP.cost_center] = true;
        costCenterScopes[budgetmap.DEFAULT_SCOPE_MAP.cost_center_user] = true;
        if (costCenterMapped.budget_scope) {
            costCenterScopes[costCenterMapped.budget_scope] = true;
        }
        if (costCenterUserMapped.budget_scope) {
            costCenterScopes[costCenterUserMapped.budget_scope] = true;
        }
        if (obs) {
            (obs.resources || []).forEach(function (r) {
                var k = key(r.type, r.name);
                if (!outgoingApproved[k] && !(removedResourceKeys[n] && removedResourceKeys[n][k])) {
                    clearToRetire = false;
                    errors.push(util.issue('retired_cost_center_resources_remain',
                        'Retired cost center "' + center.name + '" still contains ' + r.type + ' ' + r.name,
                        r.type + ':' + r.name));
                }
            });
        }
        (observed.budgets || []).forEach(function (b) {
            var observedCenter = lower(b.budget_entity_name);
            var handled = b.id !== undefined && b.id !== null && deletedBudgetIds[typeof b.id + ':' + b.id];
            if (observedCenter !== n || !costCenterScopes[b.budget_scope]) {
                return;
            }
            if (!handled) {
                clearToRetire = false;
                errors.push(util.issue('retired_cost_center_budgets_remain',
                    'Retired cost center "' + center.name + '" still has budget "' + (b.id || 'unknown') + '" that is not explicitly handled',
                    'Budget:' + b.budget_scope + ':' + (b.budget_entity_name || 'all')));
            }
        });
        if (obs && clearToRetire) {
            ops.push({ kind: 'delete_cost_center', costCenter: centers.retired[n].name, githubId: centers.observedActive[n].id,
                description: 'Delete cost center "' + centers.retired[n].name + '"' });
        }
    });

    ops = ops.map(function (op, i) { return { op: i, kind: op.kind, rank: KIND_ORDER.indexOf(op.kind), body: op }; });
    ops = util.sortBy(ops, function (o) { return (100 + o.rank) + '-' + (1000000 + o.op); }).map(function (o, i) {
        var out = {};
        var k;
        out.id = 'op-' + (i + 1);
        for (k in o.body) {
            if (Object.prototype.hasOwnProperty.call(o.body, k)) { out[k] = o.body[k]; }
        }
        return out;
    });

    return {
        operations: ops,
        errors: errors,
        warnings: warnings,
        blocked: errors.length > 0,
        summary: KIND_ORDER.reduce(function (acc, kind) {
            acc[kind] = ops.filter(function (o) { return o.kind === kind; }).length;
            return acc;
        }, {})
    };
}

module.exports = { plan: plan, withDefaults: withDefaults, indexCenters: indexCenters, KIND_ORDER: KIND_ORDER };
