"""
tools.py - The tools the planner can ask the backend to run.

The planner only chooses tools and fills in JSON criteria. It never sees
brand data and never picks the brand: the backend adds that from the login.
Keep these names in sync with the NestJS assistant module.
"""

from typing import Any, Dict, List

SEARCH_ATHLETES = "search_athletes"
GET_ATHLETE_DETAILS = "get_athlete_details"
GET_SHORTLIST = "get_shortlist"
GET_CAMPAIGNS = "get_campaigns"
GET_PARTNERSHIP_REQUESTS = "get_partnership_requests"
GET_TEAM_OVERVIEW = "get_team_overview"
PLATFORM_HELP = "platform_help"
ANSWER_DIRECTLY = "answer_directly"

TOOL_NAMES = {
    SEARCH_ATHLETES,
    GET_ATHLETE_DETAILS,
    GET_SHORTLIST,
    GET_CAMPAIGNS,
    GET_PARTNERSHIP_REQUESTS,
    GET_TEAM_OVERVIEW,
    PLATFORM_HELP,
    ANSWER_DIRECTLY,
}

HELP_TOPICS = [
    "request_partnership",
    "create_campaign",
    "shortlist",
    "review",
    "team",
    "discovery",
    "compare",
    "general",
]

SCORE = {"type": "integer", "minimum": 0, "maximum": 100}

PARTNERSHIP_STATUSES = [
    "pending",
    "contacted",
    "negotiating",
    "accepted",
    "rejected",
    "withdrawn",
    "completed",
]

PERSON = {
    "type": "string",
    "description": (
        "A colleague's name as the user wrote it (from VIEWER people when possible). "
        "Only for owners and managers. Never the user themselves: use the 'mine' options instead."
    ),
}

CAMPAIGN_NAME = {
    "type": "string",
    "description": "A campaign name as the user wrote it (e.g. 'Asthma Awareness'). Only the name, no extra words.",
}


def _tool(name: str, description: str, properties: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "additionalProperties": False,
            },
        },
    }


TOOLS: List[Dict[str, Any]] = [
    _tool(
        SEARCH_ATHLETES,
        "Search the verified athlete database. Results are ranked by the "
        "HealthLete match score for the user's brand.",
        {
            "conditions": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 5,
                "description": "Exact names from the CONDITION CATALOG. A main condition (e.g. Diabetes) includes all its types; use a type (e.g. Diabetes (Type 1)) only when the user names it.",
            },
            "sport": {
                "type": "string",
                "description": "Exact name from the SPORT CATALOG, or a league such as NBA or NFL.",
            },
            "query": {
                "type": "string",
                "description": (
                    "An athlete's name, or a topic the catalogs can't express "
                    "(e.g. 'Pfizer', 'open about mental health'). Never repeat a "
                    "catalog condition here, and never add descriptive words such as "
                    "'publicly disclosed', 'personal', 'diagnosis', 'survivor', "
                    "'campaign' or a brand's name. Leave empty when conditions/sport/"
                    "country already cover the request."
                ),
            },
            "country": {"type": "string"},
            "min_match_score": SCORE,
            "min_credibility": SCORE,
            "min_trust": SCORE,
            "min_followers": {"type": "integer", "minimum": 0},
            "max_followers": {"type": "integer", "minimum": 0},
            "sort_by": {
                "type": "string",
                "enum": ["match", "resonance", "credibility", "trust"],
            },
            "relationship": {
                "type": "string",
                "enum": ["personal", "family", "advocacy"],
                "description": (
                    "Only athletes whose verified evidence shows this connection to "
                    "the condition. 'personal' = their own diagnosis (set it for "
                    "'personal diagnosis', 'diagnosed with', 'survivor', 'own "
                    "experience', or when family/advocacy connections are excluded). "
                    "'family' = a family member's condition (caregivers). "
                    "'advocacy' = advocacy only. Omit when the user doesn't say."
                ),
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
        },
    ),
    _tool(
        GET_ATHLETE_DETAILS,
        "Full profile of ONE named athlete: bio, sport, health story and "
        "advocacy, the user's brand scores and why, audience (age, gender, "
        "countries, interests, real followers), social accounts (followers, "
        "engagement, estimated post price), recent posts, brand safety and the "
        "user's partnership requests with them.",
        {
            "name": {
                "type": "string",
                "description": "The athlete's name as the user wrote it.",
            },
        },
    ),
    _tool(
        GET_SHORTLIST,
        "The shortlist = athletes added to campaigns (campaign shortlists, reviewed "
        "by a manager), limited to what the user's role can see. Returns unique "
        "athletes, entries per status and per campaign. Saved athletes (private "
        "bookmarks) are a different list: only with list 'saved'.",
        {
            "list": {
                "type": "string",
                "enum": ["campaigns", "saved"],
                "description": (
                    "'saved' only when the user says saved / bookmarked / favourite athletes. "
                    "Otherwise omit (campaign shortlist)."
                ),
            },
            "campaign": CAMPAIGN_NAME,
            "status": {
                "type": "string",
                "enum": ["shortlisted", "approved", "rejected"],
                "description": "'shortlisted' = waiting for review / pending approval.",
            },
            "condition": {"type": "string", "description": "Only athletes with this health condition."},
            "person": {**PERSON, "description": PERSON["description"] + " Athletes this person added."},
            "added_by_me": {
                "type": "boolean",
                "description": "true for 'athletes I added / my picks' in campaign shortlists.",
            },
        },
    ),
    _tool(
        GET_CAMPAIGNS,
        "List campaigns the user can see (owner: whole organization, manager: "
        "their team, member: campaigns assigned to them). 'submitted' means active.",
        {
            "status": {"type": "string", "enum": ["draft", "submitted", "completed"]},
            "scope": {
                "type": "string",
                "enum": ["all", "team", "mine"],
                "description": (
                    "'team' = one team's campaigns (set `team` when a team is named), "
                    "'mine' = campaigns the user created. Omit for 'my/all/our campaigns'."
                ),
            },
            "team": {
                "type": "string",
                "description": "A team name the user mentioned, from VIEWER teams when possible.",
            },
            "campaign": CAMPAIGN_NAME,
            "person": {**PERSON, "description": PERSON["description"] + " Campaigns they created or are assigned to."},
        },
    ),
    _tool(
        GET_PARTNERSHIP_REQUESTS,
        "List partnership requests the user can see (owner: whole organization, "
        "manager: their team, member: their own and their assigned campaigns').",
        {
            "status": {"type": "string", "enum": PARTNERSHIP_STATUSES},
            "campaign": CAMPAIGN_NAME,
            "person": {**PERSON, "description": PERSON["description"] + " Requests they sent."},
            "scope": {
                "type": "string",
                "enum": ["all", "mine"],
                "description": "'mine' = requests the user sent themselves.",
            },
        },
    ),
    _tool(
        GET_TEAM_OVERVIEW,
        "Everything about one team: manager, members (active/inactive), the "
        "team's campaigns with shortlist counts, and its partnership requests. "
        "Owners can ask about any team; managers get their own team.",
        {
            "team": {
                "type": "string",
                "description": "The team name the user mentioned (from VIEWER teams when possible). Omit for 'my team'.",
            },
        },
    ),
    _tool(
        PLATFORM_HELP,
        "How to use the HealthLete platform.",
        {"topic": {"type": "string", "enum": HELP_TOPICS}},
    ),
    _tool(
        ANSWER_DIRECTLY,
        "Greetings, thanks, or anything off-topic that needs no data.",
        {},
    ),
]
