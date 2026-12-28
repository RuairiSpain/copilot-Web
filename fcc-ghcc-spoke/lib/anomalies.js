'use strict';

var util = require('./util');
var budgetmap = require('./budgetmap');
var resolveMod = require('./resolve');
var planMod = require('./plan');
var reconcileMod = require('./reconcile');
var errors = require('./errors');

var lower = util.lower;
var key = util.key;

var CHECKS = {
    LICENSED_USER_UNALLOCATED: 'licensed_user_unallocated',
    USER_IN_TEAMS_OF_TWO_COST_CENTERS: 'user_in_teams_of_two_cost_centers',
    COST_CENTER_BUDGET: 'cost_center_budget',
    OVERLAPPING_BUDGETS: 'overlapping_budgets',
    USER_BUDGET_ZERO: 'user_budget_zero',
    REPO_PROPERTY: 'repo_property',
    SPEND_SPIKE: 'spend_spike',
    BUDGET_THRESHOLD: 'budget_threshold',
    POOL_THRESHOLD: 'pool_threshold',
    EXPIRED_OVERRIDE_ACTIVE: 'expired_override_active'
};

var SEVERITY_RANK = { high: 0, medium: 1, alert: 2, low: 3 };

var DEFAULT_SPIKE = {
    multiplier: 3,        /* today must be at least this many times the baseline */
    baselineDays: 28,     /* days before the latest day that make up the baseline */
    minHistoryDays: 7,    /* no spike is raised until this many days of history exist */
    minUsd: 25,           /* ignore small amounts */
    floorUsd: 5,          /* a baseline below this counts as this, so with no history a day needs at least multiplier x this, and minUsd */
    severity: 'medium'    /* PRD 4.6 leaves the severity configurable */
};

function addDays(iso, delta) {
    var p = iso.split('-');
    return new Date(Date.UTC(parseInt(p[0], 10), parseInt(p[1], 10) - 1, parseInt(p[2], 10) + delta)).toISOString().slice(0, 10);
}

function fixed(n) {
    return (Math.round(n * 100) / 100).toFixed(2);
}

function exactIdentity(value) {
    var text = JSON.stringify([value]);
    var out = '';
    var i;
    for (i = 0; i < text.length; i++) {
        out += ('0000' + text.charCodeAt(i).toString(16)).slice(-4);
    }
    return 'v2-' + out;
}

function migrateRepoPropertyAnomalyKey(legacyKey, discriminator) {
    var separator = typeof legacyKey === 'string' ? legacyKey.lastIndexOf(':') : -1;
    var oldSuffix = separator >= 0 ? legacyKey.slice(separator + 1) : '';
    if (typeof legacyKey !== 'string' || legacyKey.indexOf(CHECKS.REPO_PROPERTY + ':Repo:') !== 0 ||
            separator <= (CHECKS.REPO_PROPERTY + ':Repo:').length || !/^[0-9a-z]+$/.test(oldSuffix) ||
            typeof discriminator !== 'string' || util.hash(discriminator) !== oldSuffix) {
        throw new errors.GHCCError(errors.KINDS.PRECONDITION, 'legacy repo-property key and verified value do not match');
    }
    return legacyKey.slice(0, separator + 1) + exactIdentity(discriminator);
}

function repoIdentity(org, repo) {
    return lower(org + '/' + repo);
}

function availabilityValue(observed, usage) {
    var coverage = Object.create(null);
    var repoCoverage = [];
    (observed.repoProperties || []).forEach(function (r) {
        var id = repoIdentity(r.org, r.repo);
        if (!coverage[id]) {
            coverage[id] = true;
            repoCoverage.push(id);
        }
    });
    repoCoverage.sort();
    return {
        repo: Array.isArray(observed.repoProperties),
        repoCoverage: repoCoverage,
        centerUsage: Array.isArray(usage.daily),
        userUsage: Array.isArray(usage.userDaily),
        pools: usage.pools !== undefined && usage.pools !== null
    };
}

function normalizeRepoCoverage(availability) {
    var source = availability && availability.repoCoverage;
    var result = Object.create(null);
    var i, item, id;
    if (!Array.isArray(source)) { return null; }
    for (i = 0; i < source.length; i++) {
        item = source[i];
        id = typeof item === 'string' ? lower(item) :
            repoIdentity(item && item.org, item && item.repo);
        if (id) { result[id] = true; }
    }
    return result;
}

function repoIdentityFromAnomalyKey(anomalyKey) {
    var prefix = CHECKS.REPO_PROPERTY + ':';
    var subject, hashSeparator;
    if (anomalyKey.indexOf(prefix) !== 0) { return null; }
    hashSeparator = anomalyKey.lastIndexOf(':');
    if (hashSeparator < prefix.length) { return null; }
    subject = anomalyKey.slice(prefix.length, hashSeparator);
    if (subject.indexOf('Repo:') === 0) { subject = subject.slice('Repo:'.length); }
    return lower(subject);
}

function withDefaults(options) {
    var o = options || {};
    var spike = {};
    var k;
    for (k in DEFAULT_SPIKE) {
        if (Object.prototype.hasOwnProperty.call(DEFAULT_SPIKE, k)) {
            spike[k] = o.spike && o.spike[k] !== undefined ? o.spike[k] : DEFAULT_SPIKE[k];
        }
    }
    return {
        policy: planMod.withDefaults(o.policy),
        today: o.today,
        thresholds: (o.thresholds || [75, 90, 100]).slice().sort(function (a, b) { return a - b; }),
        spike: spike
    };
}

/*
 * Looks for misconfigurations and unusual spend (PRD 4.6). Pure: no clock, no network.
 *
 *   desired   as for plan()
 *   observed  as for plan(); observed.repoProperties is optional
 *   usage     { daily: [{ date, costCenter, usd }], userDaily: [{ date, login, usd }], pools: { costCenterName: limitUsd } }
 *             every part is optional; checks that need missing data are skipped
 *   options   { policy, today (YYYY-MM-DD, required), thresholds: [75, 90, 100],
 *               spike: { multiplier, baselineDays, minHistoryDays, minUsd, floorUsd, severity } }
 *
 * Each item: { key, check, subject, severity, message, details }. `key` is stable, so the same
 * condition always gets the same key and reconcileAnomalies() can avoid duplicates. Items are
 * ordered by severity, then check, then subject.
 */
function detectAnomalies(desired, observed, usage, optionsIn) {
    var o = withDefaults(optionsIn);
    var u = usage || {};
    var today = o.today;
    var centers = planMod.indexCenters(desired, observed);
    var resolution = resolveMod.resolve(desired, o.policy);
    var scopeMap = o.policy.budgetScopeMap || budgetmap.DEFAULT_SCOPE_MAP;
    var items = [];
    var itemKeys = Object.create(null);
    var location = {};
    var budgetsByIdentity = {};
    var centerBudget = Object.create(null);
    var knownValues = Object.create(null);
    var teamCenter = Object.create(null);
    var conflictTeamsByLogin = Object.create(null);
    var currentOverrideConfigurations = Object.create(null);
    var fallbackCenters = Object.create(null);

    if (!today) {
        throw new Error('options.today is required (YYYY-MM-DD)');
    }
    var comparisonDate = typeof today === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(today) ?
        new Date(today + 'T00:00:00Z') : null;
    if (!comparisonDate || isNaN(comparisonDate.getTime()) || comparisonDate.toISOString().slice(0, 10) !== today) {
        throw new Error('options.today must be a valid YYYY-MM-DD date');
    }

    function add(check, subject, severity, message, discriminator, details, keySubject) {
        var itemKey = check + ':' + (keySubject || subject) + ':' +
            (check === CHECKS.REPO_PROPERTY ? exactIdentity(String(discriminator)) : util.hash(String(discriminator)));
        if (itemKeys[itemKey]) { return; }
        itemKeys[itemKey] = true;
        items.push({
            key: itemKey,
            check: check,
            subject: subject,
            severity: severity,
            message: message,
            details: details || {}
        });
    }

    function identityOfObservedBudget(budget) {
        if (budget.budget_scope === scopeMap.override && budget.user) {
            return budgetmap.identityOfObserved({
                budget_scope: budget.budget_scope,
                budget_entity_name: '',
                user: budget.user
            });
        }
        return budgetmap.identityOfObserved(budget);
    }

    Object.keys(centers.observedActive).forEach(function (n) {
        (centers.observedActive[n].resources || []).forEach(function (r) {
            location[key(r.type, r.name)] = centers.observedActive[n].name;
        });
        knownValues[n] = centers.observedActive[n].name;
    });
    Object.keys(centers.approved).forEach(function (n) { knownValues[n] = centers.approved[n].name; });

    (observed.budgets || []).forEach(function (b) {
        var id = identityOfObservedBudget(b);
        budgetsByIdentity[id] = budgetsByIdentity[id] || [];
        budgetsByIdentity[id].push(b);
        if (b.budget_scope === scopeMap.cost_center) {
            centerBudget[lower(b.budget_entity_name)] = centerBudget[lower(b.budget_entity_name)] || [];
            centerBudget[lower(b.budget_entity_name)].push(b);
        }
    });

    Object.keys(desired.teamMembers || {}).sort().forEach(function (slug) {
        var center = location[key('Team', slug)];
        if (!center) { return; }
        (desired.teamMembers[slug] || []).forEach(function (login) {
            if (!teamCenter[lower(login)]) { teamCenter[lower(login)] = center; }
        });
    });
    (desired.fundingTeams || []).forEach(function (team) {
        var members = desired.teamMembers || {};
        var list = Object.prototype.hasOwnProperty.call(members, team.slug) ? (members[team.slug] || []) : [];
        var seen = Object.create(null);
        list.forEach(function (member) {
            var login = lower(member);
            if (seen[login]) { return; }
            seen[login] = true;
            conflictTeamsByLogin[login] = conflictTeamsByLogin[login] || [];
            conflictTeamsByLogin[login].push([lower(team.slug), lower(team.costCenter)]);
        });
    });
    (desired.orgs || []).forEach(function (org) {
        if (org.state === undefined || org.state === 'active') {
            fallbackCenters[lower(org.fallbackCostCenter || ('UNALLOCATED-' + org.login))] = true;
        }
    });

    /* Where a user really is in GitHub: a direct resource, else a team they belong to, else their org's placement. */
    function observedCenterOf(user) {
        var login = user.login;
        if (location[key('User', login)]) { return location[key('User', login)]; }
        if (teamCenter[lower(login)]) { return teamCenter[lower(login)]; }
        if (user.org && location[key('Org', user.org)]) { return location[key('Org', user.org)]; }
        return null;
    }

    /* Licensed users who are in a fallback cost center, or in none. */
    (desired.users || []).forEach(function (user) {
        var center;
        if (!user.licensed) { return; }
        center = observedCenterOf(user);
        if (!center) {
            add(CHECKS.LICENSED_USER_UNALLOCATED, 'User:' + user.login, 'high', 'Licensed user ' + user.login + ' is in no cost center', 'none', { center: null });
        } else if (/^unallocated-/.test(lower(center)) || fallbackCenters[lower(center)]) {
            add(CHECKS.LICENSED_USER_UNALLOCATED, 'User:' + user.login, 'high', 'Licensed user ' + user.login + ' is in the fallback cost center ' + center, center, { center: center });
        }
    });

    /* A user in funding teams of two cost centers. */
    resolution.errors.forEach(function (e) {
        if (e.code === 'user_in_teams_of_different_cost_centers') {
            var login = lower(e.subject.slice('User:'.length));
            var identities = (conflictTeamsByLogin[login] || []).slice();
            identities.sort(function (a, b) {
                var x = JSON.stringify(a);
                var y = JSON.stringify(b);
                return x < y ? -1 : (x > y ? 1 : 0);
            });
            add(CHECKS.USER_IN_TEAMS_OF_TWO_COST_CENTERS, e.subject, 'high', e.message, JSON.stringify(identities), {});
        }
    });

    /* A cost center with no budget, or with stop usage off. */
    util.sortBy(Object.keys(centers.observedActive), function (n) { return n; }).forEach(function (n) {
        var name = centers.observedActive[n].name;
        var budgets = centerBudget[n] || [];
        var unprotected = budgets.filter(function (b) { return b.prevent_further_usage !== true; });
        if (!budgets.length) {
            add(CHECKS.COST_CENTER_BUDGET, 'CostCenter:' + name, 'high', 'Cost center "' + name + '" has no budget', 'none', { reason: 'no_budget' });
        } else if (unprotected.length) {
            var ids = unprotected.map(function (b) { return b.id; }).sort();
            add(CHECKS.COST_CENTER_BUDGET, 'CostCenter:' + name, 'high', 'A budget for "' + name + '" does not stop usage when it is reached', 'stop_off', { reason: 'stop_usage_off', budgetId: ids[0], budgetIds: ids });
        }
    });

    /* More than one budget for the same scope, entity and user. */
    Object.keys(budgetsByIdentity).sort().forEach(function (id) {
        var list = budgetsByIdentity[id];
        var first = list[0];
        var ids;
        if (list.length > 1) {
            ids = list.map(function (b) { return b.id; }).sort();
            add(CHECKS.OVERLAPPING_BUDGETS, 'Budget:' + first.budget_scope + ':' + (first.budget_entity_name || first.user || 'all'), 'medium',
                list.length + ' budgets overlap for the same target (' + ids.join(', ') + ')', ids.join(','), { budgetIds: ids },
                'Budget:' + id);
        }
    });

    /* A per-user budget of $0. */
    (observed.budgets || []).forEach(function (b) {
        if ([scopeMap.override, scopeMap.universal_user, scopeMap.cost_center_user].indexOf(b.budget_scope) !== -1 && b.budget_amount === 0) {
            add(CHECKS.USER_BUDGET_ZERO, 'Budget:' + b.budget_scope + ':' + (b.user || b.budget_entity_name || 'all'), 'medium',
                'A user budget is set to $0, which blocks the user', b.id, { budgetId: b.id });
        }
    });

    /* Repos with no property or an invalid value, with a likely intended value when one is close. */
    (observed.repoProperties || []).forEach(function (r) {
        var best = null;
        var bestDistance = 3;
        var name, d, subject;
        if (r.value && knownValues[lower(r.value)]) { return; }
        subject = 'Repo:' + r.org + '/' + r.repo;
        for (name in knownValues) {
            if (r.value && Object.prototype.hasOwnProperty.call(knownValues, name)) {
                d = util.distance(lower(r.value), name);
                if (d < bestDistance) { bestDistance = d; best = knownValues[name]; }
            }
        }
        add(CHECKS.REPO_PROPERTY, subject, 'medium',
            r.value ? subject + ' has cost_center "' + r.value + '", which matches no cost center' + (best ? '; did you mean "' + best + '"?' : '') : subject + ' has no cost_center property',
            r.value || '', { value: r.value || null, proposed: best });
    });

    (desired.budgets || []).forEach(function (other) {
        var live, id;
        if (other.scope !== 'override' || util.stateOf(other) !== 'approved' || !other.expiry || other.expiry < today) { return; }
        live = budgetmap.toGithub(other, o.policy.budgetScopeMap);
        id = budgetmap.identityOfMapped(live);
        currentOverrideConfigurations[JSON.stringify([id, live.budget_amount, live.prevent_further_usage])] = true;
    });

    /* Overrides that should have expired but are still in GitHub. */
    (desired.budgets || []).forEach(function (b) {
        var mapped, id, matching;
        if (b.scope !== 'override' || util.stateOf(b) === 'draft' || !b.expiry || b.expiry >= today) { return; }
        mapped = budgetmap.toGithub(b, o.policy.budgetScopeMap);
        id = budgetmap.identityOfMapped(mapped);
        matching = (budgetsByIdentity[id] || []).filter(function (observedBudget) {
            if (observedBudget.budget_amount !== mapped.budget_amount || observedBudget.prevent_further_usage !== mapped.prevent_further_usage) { return false; }
            return !currentOverrideConfigurations[JSON.stringify([id, observedBudget.budget_amount, observedBudget.prevent_further_usage])];
        });
        if (matching.length) {
            add(CHECKS.EXPIRED_OVERRIDE_ACTIVE, 'Budget:override:' + b.user, 'medium',
                'The override for ' + b.user + ' expired on ' + b.expiry + ' but is still active', b.expiry, { expiry: b.expiry, budgetId: matching[0].id });
        }
    });

    /* Spend against budget and pool, and spend spikes. */
    (function usageChecks() {
        var month = today.slice(0, 7);
        var spendByCenter = Object.create(null);
        var spendRemainder = Object.create(null);
        var pools = Object.create(null);
        var series = { center: Object.create(null), user: Object.create(null) };

        Object.keys(u.pools || {}).sort().forEach(function (name) {
            var n = lower(name);
            if (u.pools[name] > 0 && (pools[n] === undefined || u.pools[name] < pools[n])) { pools[n] = u.pools[name]; }
        });

        function collect(rows, kind, field) {
            (rows || []).forEach(function (r) {
                var subject = lower(r[field]);
                var previous, adjusted, total;
                if (r.date > today) { return; }
                series[kind][subject] = series[kind][subject] || { name: r[field], byDate: Object.create(null) };
                series[kind][subject].byDate[r.date] = (series[kind][subject].byDate[r.date] || 0) + r.usd;
                if (kind === 'center' && r.date.slice(0, 7) === month) {
                    previous = spendByCenter[subject] || 0;
                    adjusted = r.usd - (spendRemainder[subject] || 0);
                    total = previous + adjusted;
                    spendRemainder[subject] = (total - previous) - adjusted;
                    spendByCenter[subject] = total;
                }
            });
        }
        collect(u.daily, 'center', 'costCenter');
        collect(u.userDaily, 'user', 'login');

        function thresholdLevel(percent) {
            var level = null;
            o.thresholds.forEach(function (t) {
                if (percent >= t || Math.abs(percent - t) <= Math.max(1, Math.abs(t)) * 1.7763568394002505e-15) { level = t; }
            });
            return level;
        }

        function displayPercent(percent) {
            var nearest = Math.round(percent);
            if (Math.abs(percent - nearest) <= Math.max(1, Math.abs(nearest)) * 1.7763568394002505e-15) { return nearest; }
            return Math.floor(percent);
        }

        Object.keys(spendByCenter).sort().forEach(function (n) {
            var name = series.center[n].name;
            var budgets = (centerBudget[n] || []).filter(function (b) { return b.budget_amount > 0; }).sort(function (a, b) { return a.budget_amount - b.budget_amount; });
            var b = budgets[0];
            var pool = pools[n];
            var spent = spendByCenter[n];
            var level, percent;
            if (b && b.budget_amount > 0) {
                percent = spent / b.budget_amount * 100;
                level = thresholdLevel(percent);
                if (level !== null) {
                    add(CHECKS.BUDGET_THRESHOLD, 'CostCenter:' + name, 'alert',
                        '"' + name + '" is at ' + displayPercent(percent) + '% of its $' + b.budget_amount + ' budget ($' + fixed(spent) + ' spent this month)',
                        month + ':' + level, { level: level, percent: displayPercent(percent), spent: spent, budget: b.budget_amount, month: month }, 'CostCenter:' + n);
                }
            }
            if (pool > 0) {
                percent = spent / pool * 100;
                level = thresholdLevel(percent);
                if (level !== null) {
                    add(CHECKS.POOL_THRESHOLD, 'CostCenter:' + name, 'alert',
                        '"' + name + '" is at ' + displayPercent(percent) + '% of its $' + pool + ' pool ($' + fixed(spent) + ' spent this month)',
                        month + ':' + level, { level: level, percent: displayPercent(percent), spent: spent, pool: pool, month: month }, 'CostCenter:' + n);
                }
            }
        });

        /* Spikes: the latest day with data against the daily average of the days before it. */
        ['center', 'user'].forEach(function (kind) {
            Object.keys(series[kind]).sort().forEach(function (n) {
                var s = series[kind][n];
                var dates = Object.keys(s.byDate).sort();
                var latest = dates[dates.length - 1];
                var current = s.byDate[latest];
                var sum = 0;
                var i, average, label, days = 0, baseline;
                if (dates[0] > addDays(latest, -o.spike.minHistoryDays)) { return; }
                for (i = 1; i <= o.spike.baselineDays && addDays(latest, -i) >= dates[0]; i++) {
                    sum += s.byDate[addDays(latest, -i)] || 0;
                    days++;
                }
                if (!days) { return; }
                average = sum / days;
                baseline = Math.max(average, o.spike.floorUsd);
                if (current >= o.spike.minUsd && current >= o.spike.multiplier * Math.max(average, o.spike.floorUsd)) {
                    label = kind === 'center' ? 'CostCenter:' : 'User:';
                    add(CHECKS.SPEND_SPIKE, label + s.name, o.spike.severity,
                        s.name + ' spent $' + fixed(current) + ' on ' + latest + ', ' + (Math.round(current / baseline * 10) / 10) + 'x the ' + days + '-day daily average of $' + fixed(average) + (baseline > average ? ' (using a $' + fixed(baseline) + ' floor)' : ''),
                        latest, { date: latest, spent: current, average: average, kind: kind }, label + n);
                }
            });
        });
    }());

    var result = util.sortBy(items, function (i) {
        return (100 + SEVERITY_RANK[i.severity]) + '|' + i.check + '|' + i.subject + '|' + i.key;
    });
    Object.defineProperty(result, 'availability', {
        value: availabilityValue(observed, u)
    });
    return result;
}

/*
 * Keeps the anomaly table free of duplicates across syncs. `existing` is [{ key, state }].
 * Open, dismissed or accepted anomalies are not raised again. Resolved threshold
 * alerts stay tracked for their month and level; other resolved anomalies can recur.
 */
function reconcileAnomalies(detected, existing, availability) {
    var available = availability || detected.availability || {};
    var repoCoverage = normalizeRepoCoverage(available);
    (existing || []).forEach(function (r) {
        if (r.key.indexOf(CHECKS.REPO_PROPERTY + ':') === 0 &&
                /^[0-9a-z]+$/.test(r.key.slice(r.key.lastIndexOf(':') + 1))) {
            throw new errors.GHCCError(errors.KINDS.PRECONDITION, 'legacy repo-property anomaly keys require migration before reconciliation');
        }
    });
    var records = (existing || []).map(function (r) {
        if (r.state === 'resolved' && /^(budget_threshold|pool_threshold):/.test(r.key)) {
            return { key: r.key, state: 'accepted' };
        }
        return r;
    });
    var result = reconcileMod.reconcileRecords(detected, records, ['open', 'dismissed', 'accepted'], ['open']);
    result.resolve = result.resolve.filter(function (k) {
        if (k.indexOf(CHECKS.REPO_PROPERTY + ':') === 0) {
            if (available.repo !== true) { return false; }
            if (repoCoverage === null) { return false; }
            return repoCoverage[repoIdentityFromAnomalyKey(k)] === true;
        }
        if (k.indexOf(CHECKS.BUDGET_THRESHOLD + ':') === 0) { return available.centerUsage === true; }
        if (k.indexOf(CHECKS.POOL_THRESHOLD + ':') === 0) { return available.centerUsage === true && available.pools === true; }
        if (k.indexOf(CHECKS.SPEND_SPIKE + ':CostCenter:') === 0) { return available.centerUsage === true; }
        if (k.indexOf(CHECKS.SPEND_SPIKE + ':User:') === 0) { return available.userUsage === true; }
        if (k.indexOf(CHECKS.SPEND_SPIKE + ':') === 0) { return false; }
        return true;
    });
    return result;
}

module.exports = {
    detectAnomalies: detectAnomalies,
    reconcileAnomalies: reconcileAnomalies,
    migrateRepoPropertyAnomalyKey: migrateRepoPropertyAnomalyKey,
    CHECKS: CHECKS,
    DEFAULT_SPIKE: DEFAULT_SPIKE
};
