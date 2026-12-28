'use strict';

var util = require('./util');
var budgetmap = require('./budgetmap');

var issue = util.issue;
var lower = util.lower;

function owns(object, property) {
    return Object.prototype.hasOwnProperty.call(object, property);
}

var validDate = util.validDate;

function expiredOverride(budget, today) {
    return budget.scope === 'override' && validDate(budget.expiry) && budget.expiry <= today;
}

/*
 * Validation rules from PRD section 6, as pure functions.
 *
 * context: { today, known, approved, retired, observedActive }
 *   known           lower-case names of cost centers that exist or will exist in this apply set
 *   approved        approved desired cost centers by lower-case name
 *   retired         retired desired cost centers by lower-case name
 *   observedActive  observed active cost centers by lower-case name
 *
 * Returns { errors, warnings }. Any error blocks the plan.
 */
function validate(desired, observed, policy, resolution, context) {
    var errors = [];
    var warnings = [];
    var today = context.today;
    var i, u, b, subject, seen, mapped, id, cap, role, count, peakCount, createCount, fallbackCenters;

    /* Duplicate cost center names. */
    seen = Object.create(null);
    (desired.costCenters || []).forEach(function (center) {
        var n = lower(center.name);
        if (util.stateOf(center) === 'draft') {
            return;
        }
        if (seen[n]) {
            errors.push(issue('duplicate_cost_center', 'Cost center "' + center.name + '" is defined more than once', 'CostCenter:' + center.name));
        }
        seen[n] = true;
    });

    fallbackCenters = Object.create(null);
    (desired.orgs || []).forEach(function (org) {
        if (org.state === undefined || org.state === 'active') {
            fallbackCenters[lower(org.fallbackCostCenter || ('UNALLOCATED-' + org.login))] = true;
        }
    });

    /* R1: every active org has exactly one UNALLOCATED fallback cost center. */
    (desired.orgs || []).forEach(function (org) {
        var fallback;
        if (org.state !== undefined && org.state !== 'active') {
            return;
        }
        fallback = lower(org.fallbackCostCenter || ('UNALLOCATED-' + org.login));
        if (!owns(context.known, fallback)) {
            errors.push(issue('org_without_fallback',
                'Org ' + org.login + ' has no UNALLOCATED fallback cost center (expected "' + (org.fallbackCostCenter || ('UNALLOCATED-' + org.login)) + '")', 'Org:' + org.login));
        }
    });

    /* R3: a direct assignment needs a request ID, an owner and a review date. */
    for (i = 0; i < (desired.users || []).length; i++) {
        u = desired.users[i];
        if (!u.directCostCenter) {
            continue;
        }
        if (!u.requestId || !u.owner || !u.reviewDate) {
            errors.push(issue('direct_assignment_incomplete',
                'Direct assignment of ' + u.login + ' needs a request ID, an owner and a review date', 'User:' + u.login));
        } else if (!validDate(u.reviewDate)) {
            errors.push(issue('direct_assignment_review_date_invalid',
                'Direct assignment of ' + u.login + ' needs a real review date in YYYY-MM-DD format', 'User:' + u.login));
        } else if (u.reviewDate < today) {
            warnings.push(issue('direct_assignment_review_overdue',
                'Direct assignment of ' + u.login + ' was due for review on ' + u.reviewDate, 'User:' + u.login));
        }
    }

    /* A licensed user must resolve to a real, non-fallback cost center. */
    (desired.users || []).forEach(function (user) {
        var center, isFallback, problem;
        if (!user.licensed) {
            return;
        }
        center = resolution.userCenter[lower(user.login)];
        isFallback = center && (/^unallocated-/.test(lower(center)) || owns(fallbackCenters, lower(center)));
        if (!center || isFallback) {
            problem = issue('licensed_user_unallocated',
                'Licensed user ' + user.login + ' ' + (center ? 'would sit in the fallback cost center ' + center : 'resolves to no cost center'), 'User:' + user.login);
            (policy.allowLicensedUnallocated ? warnings : errors).push(problem);
        }
    });

    /* Every assignment must point at a cost center that exists or is created in this apply set. */
    seen = Object.create(null);
    resolution.assignments.forEach(function (as) {
        var target = lower(as.costCenter);
        if (context.retired[target]) {
            errors.push(issue('retired_cost_center_in_use',
                as.type + ' ' + as.name + ' is still assigned to retired cost center "' + as.costCenter + '"', as.type + ':' + as.name));
        } else if (!context.known[target] && !seen[target + as.type + as.name]) {
            seen[target + as.type + as.name] = true;
            errors.push(issue('assignment_to_unknown_cost_center',
                as.type + ' ' + as.name + ' is assigned to "' + as.costCenter + '", which is not an approved cost center', as.type + ':' + as.name));
        }
    });

    /* At most the GitHub limit of active cost centers. */
    count = 0;
    seen = Object.create(null);
    Object.keys(context.known).forEach(function (n) {
        if (!owns(context.retired, n) && !owns(seen, n)) {
            seen[n] = true;
            count++;
        }
    });
    if (count > policy.maxCostCenters) {
        errors.push(issue('too_many_cost_centers',
            'The apply set would leave ' + count + ' active cost centers; the limit is ' + policy.maxCostCenters, null));
    }
    peakCount = Object.keys(context.observedActive).length;
    createCount = 0;
    Object.keys(context.approved).forEach(function (n) {
        if (!owns(context.observedActive, n)) {
            peakCount++;
            createCount++;
        }
    });
    if (createCount > 0 && peakCount > policy.maxCostCenters && peakCount !== count) {
        errors.push(issue('cost_center_peak_limit',
            'The apply set would require ' + peakCount + ' active cost centers before retired centers are deleted; the limit is ' + policy.maxCostCenters, null));
    }

    /* Budgets. */
    seen = Object.create(null);
<<<<<<< HEAD
    byCenter = Object.create(null);
=======
>>>>>>> origin/claude/servicenow-ghcc-plan-engine
    for (i = 0; i < (desired.budgets || []).length; i++) {
        b = desired.budgets[i];
        if (util.stateOf(b) === 'draft' || util.stateOf(b) === 'retired') {
            continue;
        }
        subject = 'Budget:' + b.scope + ':' + (b.entity || b.user || 'all');
        mapped = budgetmap.toGithub(b, policy.budgetScopeMap);

        if (!mapped.budget_scope) {
            errors.push(issue('budget_scope_unmapped', 'Budget scope "' + b.scope + '" has no GitHub scope in the scope map', subject));
            continue;
        }
        if (typeof b.amount !== 'number' || b.amount < 0 || !isFinite(b.amount)) {
            errors.push(issue('budget_amount_invalid', 'Budget amount must be a number of zero or more', subject));
            continue;
        }
        if ((b.amount === 0 || b.preventUsage !== true) && b.exception !== true) {
            errors.push(issue('budget_not_protective',
                'Budget ' + (b.amount === 0 ? 'is $0' : 'has stop usage off') + ' without a policy exception', subject));
        }
        if (b.scope === 'override' && !b.user) {
            errors.push(issue('override_without_user', 'An individual override must name a user', subject));
        }
        if (budgetmap.COST_CENTER_SCOPES[b.scope]) {
            if (owns(context.retired, lower(b.entity))) {
                errors.push(issue('budget_on_retired_cost_center',
                    'Budget is on retired cost center "' + b.entity + '"', subject));
            } else if (!owns(context.known, lower(b.entity))) {
                errors.push(issue('budget_on_unknown_cost_center',
                    'Budget is on cost center "' + b.entity + '", which does not exist in GitHub and is not in this apply set', subject));
            }
        }
        id = budgetmap.identityOfMapped(mapped);
        if (!expiredOverride(b, today)) {
            if (seen[id]) {
                errors.push(issue('duplicate_budget', 'More than one desired budget targets the same scope and entity', subject));
            }
            seen[id] = true;
        }

        if (b.scope === 'override' && !expiredOverride(b, today)) {
            if (!b.expiry) {
                errors.push(issue('override_without_expiry', 'An individual override needs an expiry date', subject));
            } else if (!validDate(b.expiry)) {
                errors.push(issue('override_expiry_invalid', 'An individual override expiry must be a real date in YYYY-MM-DD format', subject));
            }
            role = b.requesterRole;
            cap = owns(policy.overrideCapByRole, role) && policy.overrideCapByRole[role] !== undefined ?
                policy.overrideCapByRole[role] : policy.defaultOverrideCap;
            if (cap !== undefined && b.amount > cap) {
                errors.push(issue('override_above_cap',
                    'Override of ' + util.money(b.amount) + ' is above the ' + util.money(cap) + ' cap for ' + (role || 'this role'), subject));
            }
            if (policy.secondApproverThreshold !== undefined && b.amount > policy.secondApproverThreshold && !b.secondApprover) {
                errors.push(issue('second_approver_required',
                    'Override of ' + util.money(b.amount) + ' is above ' + util.money(policy.secondApproverThreshold) + ' and needs a second approver', subject));
            }
            if (policy.totalOverrideCap !== undefined) {
                var resolvedCenter = owns(resolution.userCenter, lower(b.user)) ? resolution.userCenter[lower(b.user)] : null;
                if (!resolvedCenter) {
                    errors.push(issue('override_user_unresolved',
                        'Override for ' + b.user + ' cannot be included in a cost center total because the user has no resolved cost center', subject));
                } else if (b.costCenter && lower(b.costCenter) !== lower(resolvedCenter)) {
                    errors.push(issue('override_cost_center_mismatch',
                        'Override cost center "' + b.costCenter + '" does not match ' + b.user + '\'s resolved cost center "' + resolvedCenter + '"', subject));
                }
            }
        }
    }
    if (policy.totalOverrideCap !== undefined) {
        validateOverrideTotals(desired, observed, policy, resolution, today, errors);
    }

    return { errors: errors, warnings: warnings };
}

<<<<<<< HEAD
module.exports = { validate: validate, validDate: validDate };
=======
/*
 * Resource changes precede budget writes. Charge an existing override to both
 * its observed and resolved centers when they differ, covering partial moves.
 * Creates precede updates, and deletes happen last.
 */
function validateOverrideTotals(desired, observed, policy, resolution, today, errors) {
    var direct = Object.create(null);
    var teams = Object.create(null);
    var members = Object.create(null);
    var existing = Object.create(null);
    var totals = Object.create(null);
    var peaks = Object.create(null);
    var selected = Object.create(null);
    var creates = [];
    var updates = [];
    var overrideScope = budgetmap.toGithub({ scope: 'override' }, policy.budgetScopeMap).budget_scope;

    function addLocation(index, login, center) {
        var k = lower(login);
        if (!k) { return; }
        index[k] = index[k] || Object.create(null);
        index[k][lower(center)] = true;
    }

    Object.keys(desired.teamMembers || {}).forEach(function (team) {
        members[lower(team)] = (members[lower(team)] || []).concat(desired.teamMembers[team] || []);
    });
    (observed.costCenters || []).forEach(function (center) {
        if (center.state !== undefined && center.state !== 'active') { return; }
        (center.resources || []).forEach(function (resource) {
            if (resource.type === 'User') {
                addLocation(direct, resource.name, center.name);
            } else if (resource.type === 'Team') {
                (members[lower(resource.name)] || []).forEach(function (login) {
                    addLocation(teams, login, center.name);
                });
            }
        });
    });

    function change(centers, amount) {
        centers.forEach(function (center) {
            totals[center] = (totals[center] || 0) + amount;
            peaks[center] = Math.max(peaks[center] || 0, totals[center]);
        });
    }

    (observed.budgets || []).forEach(function (budget) {
        var login, locations, resolved, centers, identity, amount;
        if (budget.budget_scope !== overrideScope && budget.budget_scope !== 'user' && !budget.user) { return; }
        login = lower(budget.user);
        locations = direct[login] || teams[login];
        resolved = owns(resolution.userCenter, login) && resolution.userCenter[login];
        amount = budget.budget_amount;
        if (!login || !locations || Object.keys(locations).length !== 1 || !resolved ||
                typeof amount !== 'number' || !isFinite(amount) || amount < 0 ||
                budget.budget_scope !== overrideScope) {
            errors.push(issue('observed_override_unattributable',
                'Observed user budget cannot be safely attributed to a cost center and amount', 'Budget:' + (budget.user || 'unknown')));
            return;
        }
        centers = Object.keys(locations);
        if (centers[0] !== lower(resolved)) { centers.push(lower(resolved)); }
        identity = budgetmap.identityOfObserved(budget);
        if (owns(existing, identity)) {
            errors.push(issue('observed_override_ambiguous',
                'Observed user budgets have the same identity and cannot be safely reconciled', 'Budget:' + budget.user));
            return;
        }
        existing[identity] = { amount: amount, centers: centers };
        change(centers, amount);
    });

    util.sortBy(desired.budgets || [], function (budget) {
        var inactive = util.stateOf(budget) === 'retired' || expiredOverride(budget, today);
        return (inactive ? '1-' : '0-') + budgetmap.identityOfMapped(budgetmap.toGithub(budget, policy.budgetScopeMap));
    }).forEach(function (budget) {
        var mapped, identity, resolved, previous, state = util.stateOf(budget);
        if (state === 'draft') { return; }
        mapped = budgetmap.toGithub(budget, policy.budgetScopeMap);
        if (!mapped.budget_scope) { return; }
        identity = budgetmap.identityOfMapped(mapped);
        if (owns(selected, identity)) { return; }
        selected[identity] = true;
        if (budget.scope !== 'override' && owns(existing, identity)) {
            errors.push(issue('observed_override_ambiguous',
                'A non-override budget targets an observed user budget and cannot be safely reconciled', 'Budget:' + budget.scope));
            return;
        }
        if (state === 'retired' || expiredOverride(budget, today) || budget.scope !== 'override' ||
                typeof budget.amount !== 'number' || !isFinite(budget.amount) || budget.amount < 0) { return; }
        resolved = owns(resolution.userCenter, lower(budget.user)) && resolution.userCenter[lower(budget.user)];
        if (!resolved) { return; }
        previous = existing[identity];
        if (previous) {
            updates.push({ centers: previous.centers, amount: budget.amount - previous.amount });
        } else {
            creates.push({ centers: [lower(resolved)], amount: budget.amount });
        }
    });
    creates.concat(updates).forEach(function (entry) { change(entry.centers, entry.amount); });
    Object.keys(peaks).sort().forEach(function (center) {
        if (peaks[center] > policy.totalOverrideCap) {
            errors.push(issue('total_overrides_above_cap',
                'Overrides in cost center "' + center + '" total ' + util.money(peaks[center]) + ', above the ' + util.money(policy.totalOverrideCap) + ' cap', 'CostCenter:' + center));
        }
    });
}

module.exports = { validate: validate };
>>>>>>> origin/claude/servicenow-ghcc-plan-engine
