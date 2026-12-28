'use strict';

/*
 * Spike: does setting the cost_center custom property on a repo assign the repo
 * to the cost center of that name, or must the spoke call add resources?
 * Gates Phase 5. Needs SPIKE_ORG and SPIKE_REPO (repo name inside that org).
 * The token also needs organization admin rights to define and set properties.
 * Use a dedicated throwaway repo with no existing cost-center assignment.
 * Before running against any API, set SPIKE_CONFIRM_UNASSIGNED=yes to confirm
 * that fixture. The script does not verify assignment state, and concurrent
 * changes can race the probe.
 *
 * Optional: SPIKE_POLL_SECONDS (default 30) is a finite, non-negative timeout
 * for watching for an automatic assignment.
 */

var harness = require('./_lib');
var lib = require('../lib');

var PROPERTY = 'cost_center';
var POLL_INTERVAL_MS = 5000;

function hasRepo(resources, org, repo) {
    var i, r, type, name, wanted, shortName, knownType;
    var knownTypes = ['repo', 'repository', 'repositories', 'org', 'organization', 'organizations',
        'user', 'users', 'team', 'teams'];
    wanted = (org + '/' + repo).toLowerCase();
    shortName = repo.toLowerCase();
    for (i = 0; resources && i < resources.length; i++) {
        r = resources[i];
        if (!r || typeof r.type !== 'string' || typeof r.name !== 'string') {
            throw new Error('cost center resources had an unexpected shape');
        }
        type = r.type.toLowerCase();
        knownType = false;
        if (knownTypes.indexOf(type) !== -1) {
            knownType = true;
        }
        if (!knownType) {
            throw new Error('could not safely identify resource type "' + r.type + '"');
        }
        name = r.name.toLowerCase();
        if (name === shortName || name === wanted) {
            if (type === 'repo' || type === 'repository' || type === 'repositories') {
                return true;
            }
        }
    }
    return false;
}

async function readOriginalValue(ctx, org, repo) {
    var r = await ctx.call('read current property values', 'GET',
        '/repos/' + encodeURIComponent(org) + '/' + encodeURIComponent(repo) + '/properties/values');
    var i, original = null, found = false, value, j;
    if (!r.ok || !Array.isArray(r.body)) {
        throw new Error('could not safely read the repository property values: HTTP ' + r.status);
    }
    for (i = 0; i < r.body.length; i++) {
        if (!r.body[i] || typeof r.body[i] !== 'object' ||
                typeof r.body[i].property_name !== 'string') {
            throw new Error('repository property values had an unexpected shape');
        }
        if (r.body[i].property_name === PROPERTY) {
            if (found) {
                throw new Error('repository property values contain duplicate ' + PROPERTY + ' records');
            }
            if (!Object.prototype.hasOwnProperty.call(r.body[i], 'value')) {
                throw new Error('the existing ' + PROPERTY + ' property record omitted its value');
            }
            value = r.body[i].value;
            if (value !== null && typeof value !== 'string' && !Array.isArray(value)) {
                throw new Error('the existing ' + PROPERTY + ' property value had an unsupported JSON shape');
            }
            if (Array.isArray(value)) {
                for (j = 0; j < value.length; j++) {
                    if (typeof value[j] !== 'string') {
                        throw new Error('the existing ' + PROPERTY + ' property value had an unsupported JSON shape');
                    }
                }
            }
            original = value;
            found = true;
        }
    }
    return original;
}

async function readPropertySchema(ctx, org) {
    var r = await ctx.call('read organization property schema', 'GET',
        '/orgs/' + encodeURIComponent(org) + '/properties/schema');
    var i, schema = null;
    if (!r.ok || !Array.isArray(r.body)) {
        throw new Error('could not safely read the organization property schema: HTTP ' + r.status);
    }
    for (i = 0; i < r.body.length; i++) {
        if (!r.body[i] || typeof r.body[i] !== 'object' ||
                typeof r.body[i].property_name !== 'string') {
            throw new Error('organization property schema had an unexpected shape');
        }
        if (r.body[i].property_name === PROPERTY) {
            if (schema) {
                throw new Error('organization property schema contains duplicate definitions for ' + PROPERTY);
            }
            schema = r.body[i];
        }
    }
    return schema;
}

function requireFixtureConfirmation(env) {
    if (env.SPIKE_CONFIRM_UNASSIGNED !== 'yes') {
        throw new Error('SPIKE_CONFIRM_UNASSIGNED=yes is required: use a dedicated throwaway repo with no existing cost-center assignment. The script does not verify assignment state and concurrent changes can race.');
    }
}

async function run(env) {
    var e = env || process.env;
    requireFixtureConfirmation(e);
    var ctx = harness.createContext(e);
    var org = ctx.need('SPIKE_ORG');
    var repo = ctx.need('SPIKE_REPO');
    var pollSeconds = Number(ctx.optional('SPIKE_POLL_SECONDS', '30'));
    if (!isFinite(pollSeconds) || pollSeconds < 0) {
        throw new Error('SPIKE_POLL_SECONDS must be a finite, non-negative number');
    }
    var paths = lib.endpoints.paths;
    var propsPath = '/orgs/' + encodeURIComponent(org) + '/properties/values';
    var schemaPath = '/orgs/' + encodeURIComponent(org) + '/properties/schema/' + PROPERTY;
    var automatic = false;
    var manualWorks = null;
    var waited = 0;
    var r, cc, original, schema;

    ctx.note('Operator confirmed SPIKE_CONFIRM_UNASSIGNED=yes for a dedicated unassigned throwaway repo. Assignment state is not independently verified; concurrent changes can race.');
    try {
        original = await readOriginalValue(ctx, org, repo);
        schema = await readPropertySchema(ctx, org);

        if (schema && (schema.value_type !== 'string' ||
                (Array.isArray(schema.allowed_values) && schema.allowed_values.length > 0) ||
                (schema.allowed_values !== undefined && schema.allowed_values !== null &&
                    !Array.isArray(schema.allowed_values)))) {
            throw new Error('the existing ' + PROPERTY + ' property definition is not compatible with a generated string value');
        }
        if (original !== null && typeof original !== 'string') {
            throw new Error('the existing ' + PROPERTY + ' value cannot be safely restored by this string-property probe');
        }
        if (!schema) {
            r = await ctx.call('define the missing property', 'PUT', schemaPath,
                { value_type: 'string', required: false });
            if (!r.ok) {
                throw new Error('could not define the property: HTTP ' + r.status + ' ' + JSON.stringify(r.body));
            }
            ctx.note('The property definition was created by this run and is left in place; delete it by hand if it did not exist before this run.');
        }

        cc = await ctx.createCostCenter(ctx.unique('property'));

        ctx.addCleanup('restore the original property value', async function () {
            var restored = await ctx.call('cleanup: restore property', 'PATCH', propsPath, {
                repository_names: [repo],
                properties: [{ property_name: PROPERTY, value: original }]
            });
            if (!restored.ok) {
                throw new Error('HTTP ' + restored.status + ' while restoring the original property');
            }
        });
        r = await ctx.call('set property to the cost center name', 'PATCH', propsPath, {
            repository_names: [repo],
            properties: [{ property_name: PROPERTY, value: cc.name }]
        });
        if (!r.ok) {
            throw new Error('could not set the property: HTTP ' + r.status + ' ' + JSON.stringify(r.body));
        }

        while (true) {
            r = await ctx.call('look for the repo in the cost center (waited ' + waited + 's)', 'GET', paths.costCenter(ctx.enterprise, cc.id));
            if (!r.ok || !r.body || !Array.isArray(r.body.resources)) {
                throw new Error('could not safely inspect the cost center resources: HTTP ' + r.status);
            }
            if (hasRepo(r.body.resources, org, repo)) {
                automatic = true;
                break;
            }
            if (waited >= pollSeconds) {
                break;
            }
            await ctx.sleep(POLL_INTERVAL_MS);
            waited += POLL_INTERVAL_MS / 1000;
        }

        if (!automatic) {
            r = await ctx.call('add the repo explicitly', 'POST', paths.costCenterResource(ctx.enterprise, cc.id),
                { repositories: [org + '/' + repo] });
            if (r.ok) {
                r = await ctx.call('read back after explicit add', 'GET', paths.costCenter(ctx.enterprise, cc.id));
                if (!r.ok || !r.body || !Array.isArray(r.body.resources)) {
                    throw new Error('could not verify the explicit repo assignment: HTTP ' + r.status);
                }
                manualWorks = hasRepo(r.body.resources, org, repo);
            } else {
                manualWorks = false;
            }
        }
    } finally {
        await ctx.cleanup();
    }

    if (automatic) {
        return ctx.finish('property-to-assignment', 'accepted',
            'Setting the property assigned the repo within ' + waited + 's. The spoke can set the property and verify the assignment.',
            { automatic: true, waitedSeconds: waited });
    }
    return ctx.finish('property-to-assignment', 'rejected',
        'The property alone did not assign the repo after ' + waited + 's. ' +
        (manualWorks ? 'Explicit add resources worked, so the spoke must call it.' : 'Explicit add resources also failed: read the steps.'),
        { automatic: false, waitedSeconds: waited, explicitAddWorked: manualWorks });
}

module.exports = { run: run };

if (require.main === module) {
    harness.main(run);
}
