import os
import json
from typing import List, Dict, Optional
from fastmcp import FastMCP

# Initialize the FastMCP server
mcp = FastMCP("CandidatePolicyServer")

# Elections Database
ELECTIONS_LIST = [
    {
        "id": "us_presidential_2024",
        "name": "US Presidential Election 2024",
        "description": "General election for President of the United States, held on November 5, 2024. Major candidates included Kamala Harris, Donald Trump, and nationally ballot-listed third-party candidates.",
        "source_url": "https://en.wikipedia.org/wiki/2024_United_States_presidential_election"
    },
    {
        "id": "california_senate_2024",
        "name": "California U.S. Senate Election 2024",
        "description": "Top-two general election for California's U.S. Senate seat, held on November 5, 2024. Adam Schiff and Steve Garvey advanced to the general election.",
        "source_url": "https://en.wikipedia.org/wiki/2024_United_States_Senate_elections_in_California"
    }
]

# Database of candidates and policy positions grouped by election ID
POLICIES_DATABASE = {
    "us_presidential_2024": {
        "Kamala Harris": {
            "party": "Democratic Party",
            "description": "Kamala Harris ran on protecting abortion rights, strengthening the Affordable Care Act, clean-energy investment, middle-class tax relief, housing affordability, and continued support for key alliances.",
            "source_url": "https://en.wikipedia.org/wiki/Kamala_Harris_2024_presidential_campaign",
            "policies": {
                "climate_and_energy": {
                    "position": "Invest in clean energy and use stronger federal rules to reduce emissions.",
                    "citations": ["Kamala Harris 2024 campaign overview: https://en.wikipedia.org/wiki/Kamala_Harris_2024_presidential_campaign"]
                },
                "healthcare": {
                    "position": "Strengthen the Affordable Care Act, lower prescription drug costs, and protect reproductive healthcare.",
                    "citations": ["Kamala Harris 2024 campaign overview: https://en.wikipedia.org/wiki/Kamala_Harris_2024_presidential_campaign"]
                },
                "education": {
                    "position": "Expand education access and reduce student debt burdens for working- and middle-class families.",
                    "citations": ["Kamala Harris 2024 campaign overview: https://en.wikipedia.org/wiki/Kamala_Harris_2024_presidential_campaign"]
                },
                "economy_and_taxes": {
                    "position": "Lower costs for middle-class families and ask corporations and high earners to pay more.",
                    "citations": ["Kamala Harris 2024 campaign overview: https://en.wikipedia.org/wiki/Kamala_Harris_2024_presidential_campaign"]
                },
                "foreign_policy": {
                    "position": "Work with allies, support Ukraine and Israel, and pursue diplomacy toward a ceasefire and two-state solution.",
                    "citations": ["Kamala Harris 2024 campaign overview: https://en.wikipedia.org/wiki/Kamala_Harris_2024_presidential_campaign"]
                }
            }
        },
        "Chase Oliver": {
            "party": "Libertarian Party",
            "description": "Chase Oliver ran as the Libertarian nominee, emphasizing civil liberties, sharply limited federal power, non-interventionist foreign policy, deregulation, and market-oriented reforms.",
            "source_url": "https://en.wikipedia.org/wiki/Chase_Oliver_2024_presidential_campaign",
            "policies": {
                "climate_and_energy": {
                    "position": "Use markets, innovation, and property-rights enforcement instead of broad federal climate rules.",
                    "citations": ["Chase Oliver 2024 campaign overview: https://en.wikipedia.org/wiki/Chase_Oliver_2024_presidential_campaign"]
                },
                "healthcare": {
                    "position": "Make healthcare more transparent and give people more individual choice with fewer federal rules.",
                    "citations": ["Chase Oliver 2024 campaign overview: https://en.wikipedia.org/wiki/Chase_Oliver_2024_presidential_campaign"]
                },
                "education": {
                    "position": "Reduce federal control of education and give families more choice over schooling.",
                    "citations": ["Chase Oliver 2024 campaign overview: https://en.wikipedia.org/wiki/Chase_Oliver_2024_presidential_campaign"]
                },
                "economy_and_taxes": {
                    "position": "Cut taxes, reduce federal spending, and limit government involvement in the economy.",
                    "citations": ["Chase Oliver 2024 campaign overview: https://en.wikipedia.org/wiki/Chase_Oliver_2024_presidential_campaign"]
                },
                "foreign_policy": {
                    "position": "Avoid foreign wars and reduce overseas military commitments.",
                    "citations": ["Chase Oliver 2024 campaign overview: https://en.wikipedia.org/wiki/Chase_Oliver_2024_presidential_campaign"]
                }
            }
        },
        "Donald Trump": {
            "party": "Republican Party",
            "description": "Donald Trump ran on an America First platform emphasizing fossil-fuel expansion, tax cuts, deregulation, stricter immigration enforcement, tariffs, and a more nationalist foreign policy.",
            "source_url": "https://en.wikipedia.org/wiki/Donald_Trump_2024_presidential_campaign",
            "policies": {
                "climate_and_energy": {
                    "position": "Expand domestic oil and gas production and roll back climate rules to lower energy costs.",
                    "citations": ["Donald Trump 2024 campaign overview: https://en.wikipedia.org/wiki/Donald_Trump_2024_presidential_campaign"]
                },
                "healthcare": {
                    "position": "Reduce federal healthcare rules and rely more on competition to lower costs.",
                    "citations": ["Donald Trump 2024 campaign overview: https://en.wikipedia.org/wiki/Donald_Trump_2024_presidential_campaign"]
                },
                "education": {
                    "position": "Return more education authority to states while using federal power on selected school culture issues.",
                    "citations": ["Donald Trump 2024 campaign overview: https://en.wikipedia.org/wiki/Donald_Trump_2024_presidential_campaign"]
                },
                "economy_and_taxes": {
                    "position": "Cut taxes, reduce regulation, use tariffs, and prioritize domestic manufacturing.",
                    "citations": ["Donald Trump 2024 campaign overview: https://en.wikipedia.org/wiki/Donald_Trump_2024_presidential_campaign"]
                },
                "foreign_policy": {
                    "position": "Put U.S. interests first, strengthen border security, and be more skeptical of international commitments.",
                    "citations": ["Donald Trump 2024 campaign overview: https://en.wikipedia.org/wiki/Donald_Trump_2024_presidential_campaign"]
                }
            }
        }
    },
    "california_senate_2024": {
        "Adam Schiff": {
            "party": "Democratic Party",
            "description": "Adam Schiff ran for California's U.S. Senate seat with priorities including protecting democracy, abortion rights, gun safety, housing affordability, climate action, and lowering household costs.",
            "source_url": "https://en.wikipedia.org/wiki/Adam_Schiff",
            "policies": {
                "climate_and_energy": {
                    "position": "Invest in clean energy and support stronger federal environmental protections.",
                    "citations": ["Adam Schiff 2024 Senate campaign background: https://en.wikipedia.org/wiki/Adam_Schiff"]
                },
                "healthcare": {
                    "position": "Protect reproductive rights and make healthcare more affordable.",
                    "citations": ["Adam Schiff 2024 Senate campaign background: https://en.wikipedia.org/wiki/Adam_Schiff"]
                },
                "education": {
                    "position": "Make education more affordable and expand opportunity for California families.",
                    "citations": ["Adam Schiff 2024 Senate campaign background: https://en.wikipedia.org/wiki/Adam_Schiff"]
                },
                "economy_and_taxes": {
                    "position": "Lower family costs, expand affordable housing, and strengthen middle-class economic security.",
                    "citations": ["Adam Schiff 2024 Senate campaign background: https://en.wikipedia.org/wiki/Adam_Schiff"]
                },
                "foreign_policy": {
                    "position": "Protect democratic institutions while maintaining strong national security oversight.",
                    "citations": ["Adam Schiff 2024 Senate campaign background: https://en.wikipedia.org/wiki/Adam_Schiff"]
                }
            }
        },
        "Steve Garvey": {
            "party": "Republican Party",
            "description": "Steve Garvey ran as the Republican candidate, focusing on cost of living, public safety, education, border issues, and criticism of one-party Democratic control in California.",
            "source_url": "https://en.wikipedia.org/wiki/Steve_Garvey",
            "policies": {
                "climate_and_energy": {
                    "position": "Focus on affordability, water infrastructure, and lower energy costs.",
                    "citations": ["Steve Garvey 2024 Senate campaign background: https://en.wikipedia.org/wiki/Steve_Garvey"]
                },
                "healthcare": {
                    "position": "Focus on affordability and family needs without expanding federal healthcare programs.",
                    "citations": ["Steve Garvey 2024 Senate campaign background: https://en.wikipedia.org/wiki/Steve_Garvey"]
                },
                "education": {
                    "position": "Put parents and families first and respond more firmly to school or campus disruption.",
                    "citations": ["Steve Garvey 2024 Senate campaign background: https://en.wikipedia.org/wiki/Steve_Garvey"]
                },
                "economy_and_taxes": {
                    "position": "Reduce cost-of-living pressure and challenge current economic management.",
                    "citations": ["Steve Garvey 2024 Senate campaign background: https://en.wikipedia.org/wiki/Steve_Garvey"]
                },
                "foreign_policy": {
                    "position": "Make border security and public safety higher federal priorities.",
                    "citations": ["Steve Garvey 2024 Senate campaign background: https://en.wikipedia.org/wiki/Steve_Garvey"]
                }
            }
        }
    }
}

@mcp.tool
def search_elections(query: Optional[str] = None) -> str:
    """
    Search the registered elections database for a matching election name or description.
    Args:
        query (str, optional): Search term to filter elections. If omitted, returns all elections.
    Returns:
        str: A JSON string containing matching election items.
    """
    if not query:
        return json.dumps(ELECTIONS_LIST, indent=2)
        
    query_lower = query.lower()
    matches = []
    for election in ELECTIONS_LIST:
        if query_lower in election["name"].lower() or query_lower in election["description"].lower():
            matches.append(election)
            
    return json.dumps(matches, indent=2)

@mcp.tool
def get_election_candidates(election_id: str) -> str:
    """
    Retrieves all candidates registered for a specific election.
    Args:
        election_id (str): The unique identifier for the election (e.g. 'us_presidential_2024', 'california_senate_2024').
    Returns:
        str: A JSON string listing candidate names, parties, and general platform summaries.
    """
    if election_id not in POLICIES_DATABASE:
        return json.dumps({
            "error": f"Election ID '{election_id}' not found. Available IDs: {', '.join(POLICIES_DATABASE.keys())}"
        })
        
    candidates = {}
    for name, data in POLICIES_DATABASE[election_id].items():
        candidates[name] = {
            "party": data["party"],
            "description": data["description"],
            "source_url": data.get("source_url")
        }
    return json.dumps(candidates, indent=2)

@mcp.tool
def get_election_candidate_policies(election_id: str, issue: Optional[str] = None) -> str:
    """
    Retrieves detailed policy positions and citations for all candidates in a specific election.
    Args:
        election_id (str): The unique identifier for the election (e.g. 'us_presidential_2024', 'california_senate_2024').
        issue (str, optional): The political issue area to query.
                               Must be one of: climate_and_energy, healthcare, education, economy_and_taxes, foreign_policy.
                               If omitted, returns positions across all issues.
    Returns:
        str: A JSON string containing candidate names and their corresponding policy stances.
    """
    if election_id not in POLICIES_DATABASE:
        return json.dumps({
            "error": f"Election ID '{election_id}' not found. Available IDs: {', '.join(POLICIES_DATABASE.keys())}"
        })

    valid_issues = ["climate_and_energy", "healthcare", "education", "economy_and_taxes", "foreign_policy"]
    if issue and issue not in valid_issues:
        return json.dumps({
            "error": f"Invalid issue '{issue}'. Please select one of: {', '.join(valid_issues)}"
        })

    result = {}
    for name, data in POLICIES_DATABASE[election_id].items():
        result[name] = {}
        if issue:
            if issue in data["policies"]:
                result[name][issue] = data["policies"][issue]
        else:
            result[name] = data["policies"]
            
    return json.dumps(result, indent=2)

if __name__ == "__main__":
    mcp.run()
