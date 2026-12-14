"""Discretionary dispatch policy; never applied to Guardian or coverage checks."""
import guardian_budget as budget
from guardian_health_monitor import REPO, decode

VARIABLE = 'PRIVATE_DISCRETIONARY_ACTIONS'


def paused(api):
    # Listing avoids treating an absent variable as an API failure. Read failures
    # propagate: do not spend discretionary minutes on an unknown policy.
    response = api(REPO, 'actions/variables?per_page=100')
    if response.get('total_count', len(response['variables'])) > len(response['variables']):
        raise RuntimeError('Incomplete discretionary policy inventory')
    if any(row.get('name') == 'GUARDIAN_BASIC_OWNER' and row.get('value') == budget.OWNER
           for row in response['variables']):
        if budget.current(lambda: decode(api(REPO, 'contents/' + budget.PATH + '?ref=main'))) >= 1700:
            return True
    return any(row['name'] == VARIABLE and row['value'] == 'paused'
               for row in response['variables'])
