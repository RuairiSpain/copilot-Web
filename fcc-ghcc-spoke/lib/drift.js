'use strict';

var util = require('./util');
var budgetmap = require('./budgetmap');
var resolveMod = require('./resolve');
var planMod = require('./plan');
var validateMod = require('./validate');
var errors = require('./errors');

var lower = util.lower;
var key = util.key;

var TYPES = {
    BUDGET_CHANGED: 'budget_changed',
    MEMBERSHIP_CHANGED: 'membership_changed',
    RESOURCE_MOVED: 'resource_moved',
    UNMANAGED_OBJECT: 'unmanaged_object',
    MISSING_OBJECT: 'missing_object',
    REPO_PROPERTY_DRIFT: 'repo_property_drift',
    ORG_BASELINE_MISSING: 'org_baseline_missing'
}

var MODE_RANK = { report: 0, approve: 1, auto: 2 };

/*
 * The most automatic mode each drift type may run in. A configured mode above
 * this is lowered, because the PRD requires a manager (membership) or both
 * managers (moves, R5) to approve, and because nothing safe can be undone
 * automatically for the other types.
 */
var MAX_MODE = {
    budget_changed: 'auto',
    missing_object: 'auto',
    membership_changed: 'approve',
    resource_moved: 'approve',
    unmanaged_object: 'report',
    repo_property_drift: 'report',
    org_baseline_missing: 'report'
};

/* What PRD 4.5 suggests once an org has run in report mode long enough. Every org starts in report mode (X1). */
var RECOMMENDED_MODES = {
    budget_changed: 'auto',
    missing_object: 'auto',
    membership_changed: 'approve',
    resource_moved: 'approve',
    unmanaged_object: 'report',
    repo_property_drift: 'report',
    org_baseline_missing: 'report'
};

var TYPE_ORDER = [TYPES.ORG_BASELINE_MISSING, TYPES.MISSING_OBJECT, TYPES.BUDGET_CHANGED, TYPES.MEMBERSHIP_CHANGED,
    TYPES.RESOURCE_MOVED, TYPES.REPO_PROPERTY_DRIFT, TYPES.UNMANAGED_OBJECT];

function budgetText(amount, prevent) {
    return util.money(amount) + ', stop usage ' + (prevent ? 'on' : 'off');
}

function exactIdentity(values) {
    var text = JSON.stringify(values);
    var out = '';
    var i;
    for (i = 0; i < text.length; i++) {
        out += ('0000' + text.charCodeAt(i).toString(16)).slice(-4);
    }
    return out;
}

/*
 * Compares what GitHub holds with what ServiceNow says it should hold, and
 * reports every difference as a drift item.
 *
 * `desired` must hold only records that have already been applied. A change
 * that is approved but not yet applied is pending, not drift; plan() handles it.
 *
 *   observed.costCenters   as for plan()
 *   observed.budgets       as for plan()
 *   observed.repoProperties  optional [{ org, repo, value }]
 *   observed.orgProperties   optional { orgLogin: { costCenterDefined } }
 *
 *   options.policy   as for plan() (teamsSupported, budgetScopeMap)
 *   options.today    YYYY-MM-DD comparison date, required when processing overrides
 *   options.modes    { defaults: { type: mode }, orgs: { orgLogin: { type: mode } } };
 *                    mode is report, approve or auto, and defaults to report for everything
 *
 * Each item: { key, type, subject, org, desired, observed, configuredMode, mode, modeNote,
 *   remediation, moveRequest, accept, actions, autoRemediate }.
 * `remediation` is a plan-shaped object that apply() can run; it is null when nothing
 * safe can be done automatically. `key` is stable: the same difference always gets the same key.
 */
function detectDrift(desired, observed, options) {
    var opts = options || {};
    var policy = planMod.withDefaults(opts.policy);
    var modes = opts.modes || {};
    var centers = planMod.indexCenters(desired, observed);
    var resolution = resolveMod.resolve(desired, policy, centers.observedActive);
    var items = [];
    var location = {};
    var assigned = {};
    var missingCenters = Object.create(null);
    var desiredNames = Object.create(null);
    var desiredBudgetIds = {};
    var knownValues = Object.create(null);
    var itemKeys = {};
    var comparisonDate;
    var policyCheck = validateMod.validate(desired, observed, policy, resolution, {
        today: opts.today, known: centers.known, approved: centers.approved,
        retired: centers.retired, observedActive: centers.observedActive
    });

    if ((desired.budgets || []).some(function (b) { return b.scope === 'override' && util.stateOf(b) === 'approved'; })) {
        comparisonDate = typeof opts.today === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(opts.today) ?
            new Date(opts.today + 'T00:00:00Z') : null;
        if (!comparisonDate || isNaN(comparisonDate.getTime()) || comparisonDate.toISOString().slice(0, 10) !== opts.today) {
            throw new errors.GHCCError(errors.KINDS.PRECONDITION, 'a valid YYYY-MM-DD comparison date is required to detect override drift');
        }
    }

    (desired.costCenters || []).forEach(function (c) {
        desiredNames[lower(c.name)] = true;
        if (util.stateOf(c) === 'approved') { knownValues[lower(c.name)] = c.name; }
    });

    function modeFor(type, org) {
        var orgModes = org && modes.orgs && modes.orgs[org];
        var configured = orgModes && Object.prototype.hasOwnProperty.call(orgModes, type) ? orgModes[type] :
            modes.defaults && Object.prototype.hasOwnProperty.call(modes.defaults, type) ? modes.defaults[type] : 'report';
        var max = MAX_MODE[type];
        var effective;
        if (typeof configured !== 'string' || !Object.prototype.hasOwnProperty.call(MODE_RANK, configured)) {
            return { configured: configured, effective: 'report', note: 'invalid mode ' + String(configured) + ': using report' };
        }
        effective = MODE_RANK[configured] > MODE_RANK[max] ? max : configured;
        return { configured: configured, effective: effective, note: effective !== configured ? 'lowered from ' + configured + ': ' + type + ' can run at most in ' + max + ' mode' : null };
    }

    function remediation(ops, requiresApproval) {
        var known = Object.create(null);
        var check = policyCheck;
        var validationErrors;
        var additionalKnown = false;
        Object.keys(centers.known).forEach(function (n) { known[n] = true; });
        ops.forEach(function (op) {
            if (op.kind === 'create_cost_center' && !centers.observedActive[lower(op.costCenter)]) {
                if (!known[lower(op.costCenter)]) {
                    known[lower(op.costCenter)] = true;
                    additionalKnown = true;
                }
            }
        });
        if (additionalKnown) {
            check = validateMod.validate(desired, observed, policy, resolution, {
                today: opts.today, known: known, approved: centers.approved,
                retired: centers.retired, observedActive: centers.observedActive
            });
        }
        validationErrors = resolution.errors.concat(check.errors);
        if (Object.keys(known).length > policy.maxCostCenters) {
            validationErrors.push(util.issue('too_many_cost_centers',
                'The remediation would exceed the active cost center limit of ' + policy.maxCostCenters, null));
        }
        return {
            operations: ops.map(function (o, i) {
                var out = { id: 'op-' + (i + 1) };
                var k;
                for (k in o) { if (Object.prototype.hasOwnProperty.call(o, k)) { out[k] = o[k]; } }
                return out;
            }),
            errors: validationErrors,
            warnings: resolution.warnings.concat(check.warnings),
            blocked: validationErrors.length > 0,
            requiresApproval: requiresApproval === true
        };
    }

    function add(type, subject, desiredText, observedText, extra) {
        var x = extra || {};
        var m = modeFor(type, x.org);
        var rem = x.remediation || null;
        var actions = [];
        var itemKey = type === TYPES.UNMANAGED_OBJECT && x.adopt && x.adopt.githubId !== undefined && x.adopt.githubId !== null ?
            type + ':GitHub:v2-' + exactIdentity([x.objectType, x.adopt.githubId]) :
            type + ':' + subject + ':v2-' + exactIdentity([desiredText, observedText]);
        if (rem && m.effective === 'approve') { rem.requiresApproval = true; }
        if (itemKeys[itemKey]) { return; }
        itemKeys[itemKey] = true;
        if (rem) { actions.push('remediate'); }
        if (x.moveRequest) { actions.push('request_move'); }
        if (x.adopt) { actions.push('adopt'); }
        if (x.accept) { actions.push('accept'); }
        items.push({
            key: itemKey,
            type: type,
            subject: subject,
            org: x.org || null,
            desired: desiredText,
            observed: observedText,
            configuredMode: m.configured,
            mode: m.effective,
            modeNote: m.note,
            remediation: rem,
            moveRequest: x.moveRequest || null,
            adopt: x.adopt || null,
            accept: x.accept || null,
            suggestion: x.suggestion || null,
            actions: actions,
            autoRemediate: m.effective === 'auto' && rem !== null && !rem.blocked && rem.requiresApproval !== true
        });
    }

    /* Where each resource is today. */
    Object.keys(centers.observedActive).forEach(function (n) {
        (centers.observedActive[n].resources || []).forEach(function (r) {
            location[key(r.type, r.name)] = n;
        });
    });
    resolution.assignments.forEach(function (a) { assigned[key(a.type, a.name)] = true; });

    /* Org baseline: the UNALLOCATED fallback and the cost_center property. */
    (desired.orgs || []).forEach(function (org) {
        var fallback = org.fallbackCostCenter || ('UNALLOCATED-' + org.login);
        var props = observed.orgProperties && observed.orgProperties[org.login];
        if (org.state !== undefined && org.state !== 'active') { return; }
        if (!centers.observedActive[lower(fallback)]) {
            missingCenters[lower(fallback)] = true;
            add(TYPES.ORG_BASELINE_MISSING, 'Org:' + org.login, 'fallback cost center "' + fallback + '"', 'not found',
                { org: org.login, remediation: remediation([{ kind: 'create_cost_center', costCenter: fallback, description: 'Create cost center "' + fallback + '"' }], false) });
        }
        if (props && props.costCenterDefined === false) {
            add(TYPES.ORG_BASELINE_MISSING, 'Org:' + org.login + '/property', 'custom property cost_center defined', 'not defined', { org: org.login });
        }
    });

    /* Cost centers that should exist. */
    util.sortBy(Object.keys(centers.approved), function (n) { return n; }).forEach(function (n) {
        var name = centers.approved[n].name;
        if (!centers.observedActive[n] && !missingCenters[n]) {
            missingCenters[n] = true;
            add(TYPES.MISSING_OBJECT, 'CostCenter:' + name, 'exists', 'not found in GitHub',
                { remediation: remediation([{ kind: 'create_cost_center', costCenter: name, description: 'Create cost center "' + name + '"' }], false) });
        }
    });

    /* Budgets: missing, changed, or not ours. */
    (desired.budgets || []).forEach(function (b) {
        var s = util.stateOf(b);
        var mapped, id, obs, subject, matches;
        if (s === 'draft') { return; }
        mapped = budgetmap.toGithub(b, policy.budgetScopeMap);
        if (!mapped.budget_scope) {
            throw new errors.GHCCError(errors.KINDS.PRECONDITION, 'budget scope "' + b.scope + '" has no valid GitHub scope mapping');
        }
        if (s !== 'approved' || (b.scope === 'override' && validateMod.validDate(b.expiry) && b.expiry <= opts.today)) {
            desiredBudgetIds[budgetmap.identityOfMapped(mapped)] = true;
            return;
        }
        id = budgetmap.identityOfMapped(mapped);
        desiredBudgetIds[id] = true;
        subject = 'Budget:' + b.scope + ':' + (b.entity || b.user || 'all');
        matches = (observed.budgets || []).filter(function (o) { return budgetmap.identityOfObserved(o) === id; });
        obs = matches[0];
        if (matches.length > 1) {
            add(TYPES.BUDGET_CHANGED, subject, budgetText(mapped.budget_amount, mapped.prevent_further_usage), 'multiple matching budgets in GitHub');
        } else if (!obs) {
            add(TYPES.MISSING_OBJECT, subject, budgetText(mapped.budget_amount, mapped.prevent_further_usage), 'not found in GitHub',
                { remediation: budgetmap.COST_CENTER_SCOPES[b.scope] && !centers.observedActive[lower(b.entity)] ? null :
                    remediation([{ kind: 'create_budget', budget: mapped, description: 'Create budget: ' + budgetText(mapped.budget_amount, mapped.prevent_further_usage) }], false) });
        } else if (obs.budget_amount !== mapped.budget_amount || obs.prevent_further_usage !== mapped.prevent_further_usage) {
            add(TYPES.BUDGET_CHANGED, subject, budgetText(mapped.budget_amount, mapped.prevent_further_usage), budgetText(obs.budget_amount, obs.prevent_further_usage), {
                remediation: remediation([{ kind: 'update_budget', githubId: obs.id, budget: mapped,
                    changes: { budget_amount: mapped.budget_amount, prevent_further_usage: mapped.prevent_further_usage },
                    description: 'Restore budget ' + subject + ' to ' + budgetText(mapped.budget_amount, mapped.prevent_further_usage) }], false),
                accept: { description: 'Accept ' + budgetText(obs.budget_amount, obs.prevent_further_usage) + ' as the desired budget for ' + subject,
                    set: { budget: subject, amount: obs.budget_amount, preventUsage: obs.prevent_further_usage } }
            });
        }
    });
    (observed.budgets || []).forEach(function (o) {
        var id = budgetmap.identityOfObserved(o);
        if (!desiredBudgetIds[id]) {
            add(TYPES.UNMANAGED_OBJECT, 'Budget:' + o.budget_scope + ':' + (o.budget_entity_name || o.user || 'all'), 'not in ServiceNow', budgetText(o.budget_amount, o.prevent_further_usage),
                { objectType: 'budget', adopt: { description: 'Adopt this budget as an unmanaged record', githubId: o.id }, accept: null });
        }
    });

    /* Resources: removed, moved or added outside the spoke. */
    resolution.assignments.forEach(function (a) {
        var target = lower(a.costCenter);
        var k = key(a.type, a.name);
        var from = location[k];
        var targetName = centers.approved[target] ? centers.approved[target].name : a.costCenter;
        if (from === undefined) {
            add(TYPES.MEMBERSHIP_CHANGED, a.type + ':' + a.name, 'in "' + targetName + '"', 'in no cost center', {
                remediation: centers.observedActive[target] ? remediation([{ kind: 'add_resources', costCenter: targetName, resources: [{ type: a.type, name: a.name }],
                    description: 'Add ' + a.type + ' ' + a.name + ' back to "' + targetName + '"' }], true) : null,
                accept: { description: 'Accept that ' + a.type + ' ' + a.name + ' is no longer in "' + targetName + '"', set: { assignment: k, remove: true } }
            });
        } else if (from !== target) {
            add(TYPES.RESOURCE_MOVED, a.type + ':' + a.name, 'in "' + targetName + '"', 'in "' + centers.observedActive[from].name + '"', {
                moveRequest: { type: a.type, name: a.name, from: centers.observedActive[from].name, to: targetName },
                accept: { description: 'Accept "' + centers.observedActive[from].name + '" as the cost center of ' + a.type + ' ' + a.name, set: { assignment: k, costCenter: centers.observedActive[from].name } }
            });
        }
    });
    util.sortBy(Object.keys(centers.approved), function (n) { return n; }).forEach(function (n) {
        var obs = centers.observedActive[n];
        var name = centers.approved[n].name;
        if (!obs || centers.approved[n].managed !== true) { return; }
        (obs.resources || []).forEach(function (r) {
            if (!assigned[key(r.type, r.name)] && resolution.implicitFallback[key(r.type, r.name)] !== n) {
                add(TYPES.MEMBERSHIP_CHANGED, r.type + ':' + r.name, 'not in "' + name + '"', 'in "' + name + '"', {
                    remediation: remediation([{ kind: 'remove_resources', costCenter: name, resources: [{ type: r.type, name: r.name }],
                        description: 'Remove ' + r.type + ' ' + r.name + ' from "' + name + '"' }], true),
                    accept: { description: 'Accept ' + r.type + ' ' + r.name + ' as a member of "' + name + '"', set: { assignment: key(r.type, r.name), costCenter: name } }
                });
            }
        });
    });

    /* Cost centers GitHub has that ServiceNow does not know. */
    Object.keys(centers.observedActive).forEach(function (n) {
        if (!desiredNames[n]) {
            add(TYPES.UNMANAGED_OBJECT, 'CostCenter:' + centers.observedActive[n].name, 'not in ServiceNow',
                'exists with ' + (centers.observedActive[n].resources || []).length + ' resources',
                { objectType: 'cost_center', adopt: { description: 'Adopt this cost center as an unmanaged record', githubId: centers.observedActive[n].id } });
        }
    });

    /* Repo properties. */
    if (observed.repoProperties) {
        var reposByName = Object.create(null);
        var propertySuggestion = function (o) {
            var best = null;
            var bestDistance = 3;
            var name, d;
            if (!o.value || knownValues[lower(o.value)]) { return null; }
            for (name in knownValues) {
                if (Object.prototype.hasOwnProperty.call(knownValues, name)) {
                    d = util.distance(lower(o.value), name);
                    if (d < bestDistance) { bestDistance = d; best = knownValues[name]; }
                }
            }
            return best ? { description: 'Set the property to "' + best + '"',
                set: { repo: o.org + '/' + o.repo, costCenterValue: best }, proposed: best } : null;
        };
        (desired.repos || []).forEach(function (r) {
            var repoKey = key('Repo', r.org + '/' + r.repo);
            if (!reposByName[repoKey]) { reposByName[repoKey] = []; }
            reposByName[repoKey].push(r);
        });
        observed.repoProperties.forEach(function (o) {
            var alreadyReported = false;
            var text;
            (reposByName[key('Repo', o.org + '/' + o.repo)] || []).forEach(function (r) {
                if (lower(o.value) !== lower(r.costCenterValue)) {
                    alreadyReported = true;
                    add(TYPES.REPO_PROPERTY_DRIFT, 'Repo:' + r.org + '/' + r.repo, 'cost_center "' + (r.costCenterValue || '') + '"', 'cost_center "' + (o.value || '') + '"',
                        { org: r.org, accept: { description: 'Accept "' + (o.value || '') + '" as the property value', set: { repo: r.org + '/' + r.repo, costCenterValue: o.value } },
                            suggestion: propertySuggestion(o) });
                }
            });
            if (alreadyReported || (o.value && knownValues[lower(o.value)])) { return; }
            text = o.value ? 'cost_center "' + o.value + '" matches no cost center' : 'no cost_center property';
            add(TYPES.REPO_PROPERTY_DRIFT, 'Repo:' + o.org + '/' + o.repo, 'a valid cost center name', text,
                { org: o.org, accept: propertySuggestion(o) });
        });
    }

    items = util.sortBy(items, function (i) { return (100 + TYPE_ORDER.indexOf(i.type)) + '|' + i.subject + '|' + i.key; });
    return items;
}

/*
 * Reconciles freshly detected drift with the drift records ServiceNow already
 * holds, so a repeated sync never creates duplicates (X4).
 *
 *   existing  [{ key, state }]; state is open, awaiting_approval, dismissed, accepted, remediated or resolved
 *   observed  the observations used by detectDrift; optional property inputs identify checked subjects
 *
 * Returns { create, resolve, unchanged } where create is detected items with no record yet,
 * resolve is keys of open records whose difference has gone, and unchanged is detected items already tracked.
 */
function reconcile(detected, existing, observed) {
    var tracked = {};
    var open = {};
    var seen = {};
    var create = [];
    var unchanged = [];
    var resolve = [];
    var coverage = observed || {};

    function checked(k) {
        var subject, org;
        if (k.indexOf('repo_property_drift:Repo:') === 0) {
            subject = k.slice('repo_property_drift:Repo:'.length, k.lastIndexOf(':'));
            return (coverage.repoProperties || []).some(function (r) { return lower(r.org + '/' + r.repo) === lower(subject); });
        }
        if (k.indexOf('org_baseline_missing:Org:') === 0 && k.slice(0, k.lastIndexOf(':')).slice(-9) === '/property') {
            org = k.slice('org_baseline_missing:Org:'.length, k.lastIndexOf(':') - 9);
            return !!(coverage.orgProperties && Object.prototype.hasOwnProperty.call(coverage.orgProperties, org) &&
                coverage.orgProperties[org] && typeof coverage.orgProperties[org].costCenterDefined === 'boolean');
        }
        return true;
    }
    (existing || []).forEach(function (r) {
        if (/^[0-9a-z]+$/.test(r.key.slice(r.key.lastIndexOf(':') + 1))) {
            throw new errors.GHCCError(errors.KINDS.PRECONDITION, 'legacy drift keys require migration before reconciliation');
        }
        if (r.state === 'open' || r.state === 'awaiting_approval' || r.state === 'dismissed') { tracked[r.key] = true; }
        if (r.state === 'open' || r.state === 'awaiting_approval') { open[r.key] = true; }
    });
    detected.forEach(function (d) {
        seen[d.key] = true;
        (tracked[d.key] ? unchanged : create).push(d);
    });
    Object.keys(open).forEach(function (k) {
        if (!seen[k] && checked(k)) { resolve.push(k); }
    });
    return { create: create, resolve: resolve.sort(), unchanged: unchanged };
}

module.exports = {
    detectDrift: detectDrift,
    reconcile: reconcile,
    TYPES: TYPES,
    MAX_MODE: MAX_MODE,
    RECOMMENDED_MODES: RECOMMENDED_MODES
};
