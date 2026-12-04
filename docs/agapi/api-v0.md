# AgAPI v0 — the contract

*Generated from `backend/agapi/v0.py` by `backend/scripts/agapi_doc.py`. Do not edit by hand.*

One contract for every client.

- **Today:** Sasha's own agent at `/next` uses it.
- **Later:** the same tools as a REST API (`POST /agapi/v0/{tool}`) and as an MCP server (one MCP tool per entry,
  the same input schema).

## Rules every call obeys

- **Scope.** Every call runs for ONE account: the caller's authenticated account. It's never an id in the input.
- **Mode.** `test` only in v0: Duffel TEST, Stripe TEST, TEST hotel bookings. `live` is refused with `mode_not_available`.
- **Idempotency.** Austen's calls require `idempotency_key`. The same key returns the first result (`replayed: true`)
  and never repeats the action.
- **Explicit yes.** `book` requires `approval.said`: the person's own words in the current turn, an explicit yes
  ("Yes", "Then book it.", "Go ahead"). Anything else is refused with `no_explicit_yes`. A client fills it
  from the person's real message, never from a model.
- **Truth.** Prices and totals only from results. Booked / paid / confirmed only from Pacioli (`get_status`).
- **Errors.** Errors are `{"ok": false, "error": {"code", "message"}}`, honest, for the caller to explain.
  Success is `{"ok": true, "result": …}`.

## The agents

| Agent | Role | Tools |
|---|---|---|
| **Magellan** | finds | `search_flights`, `search_stays`, `search_venues`, `prepare_trip`, `propose_trip`, `swap_stay`, `group_select`, `group_confirm`, `group_upload`, `group_person_add`, `group_open`, `group_limits`, `group_plan`, `group_invite_vault`, `group_list`, `plan_trip`, `check_stay`, `stay_status`, `flight_offseason` |
| **Sherlock** | checks | `check_offer`, `read_booking_route` |
| **Austen** | acts (idempotent; book needs a yes) | `choose_offer`, `save_travellers`, `hold_booking`, `book`, `hold_venue`, `book_venue`, `cancel_venue`, `group_book`, `group_swap`, `group_cancel`, `send_email`, `send_whatsapp`, `hold_stay`, `cancel_stay` |
| **Pacioli** | records — the only source of booked/paid | `get_status`, `booking_outcomes`, `start_count`, `group_invoice`, `remove_saved_card`, `get_trip`, `get_total`, `add_to_calendar`, `get_activity`, `stay_pay_link` |

## Magellan

### `search_flights`

Flights between two places on a day, cheapest first (TEST fares). Shown flights become the trip's suggestions for that leg.

**Errors:** `no_flights`, `airline_unreachable`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "origin": {
   "type": "string"
  },
  "destination": {
   "type": "string"
  },
  "date": {
   "type": "string",
   "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
  },
  "leg": {
   "enum": [
    "out",
    "back"
   ],
   "description": "out (there) or back (home); default out"
  },
  "passengers": {
   "type": "integer",
   "minimum": 1,
   "maximum": 9
  },
  "preferences": {
   "type": "string",
   "description": "e.g. direct, morning"
  }
 },
 "required": [
  "origin",
  "destination",
  "date"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "flights": {
   "type": "array",
   "items": {
    "type": "object",
    "properties": {
     "offer_id": {
      "type": "string"
     },
     "airline": {
      "type": "string"
     },
     "flights": {
      "type": "string"
     },
     "from": {
      "type": "string"
     },
     "to": {
      "type": "string"
     },
     "departs": {
      "type": "string"
     },
     "arrives": {
      "type": "string"
     },
     "stops": {
      "type": "integer"
     },
     "duration_minutes": {
      "type": "integer"
     },
     "price_eur": {
      "type": "number"
     },
     "test": {
      "const": true
     }
    }
   }
  }
 }
}
```

### `search_stays`

Places to stay in a city, best rated first: real hotels (Google), each with an ESTIMATED nightly price.

**Errors:** `city_not_covered`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "city": {
   "type": "string"
  },
  "preference": {
   "type": "string",
   "description": "e.g. on the beach, boutique"
  }
 },
 "required": [
  "city"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "stays": {
   "type": "array"
  }
 }
}
```

### `search_venues`

Restaurants, spas or other places in a city (Google listings; nothing contacted). The person sees them as photo cards and picks one by tap or voice; booking it goes through that venue's own route. Also a train, bus or ferry, or tickets (a museum, a concert): put their WHOLE request in `what` with the route as they said it (e.g. "train Madrid to Barcelona"), the day and time in open_at, how many in party — the operators' own pages come back as buttons.

**Errors:** `what_invalid`, `where_invalid`, `places_not_configured`, `already_on_screen`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "what": {
   "type": "string"
  },
  "where": {
   "type": "string"
  },
  "country": {
   "type": "string",
   "pattern": "^[A-Z]{2}$"
  },
  "open_at": {
   "type": "string",
   "description": "the local date-time wanted, YYYY-MM-DDTHH:MM (on the trip's day)"
  },
  "party": {
   "type": "integer",
   "minimum": 1,
   "maximum": 20
  }
 },
 "required": [
  "what",
  "where"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "venues": {
   "type": "array"
  }
 }
}
```

### `prepare_trip`

Start getting the trip ready in the background the moment destination, dates and party are known (and again once the origin is): the itinerary, then both legs' flights. Returns at once — keep chatting; propose_trip with the same details picks it up.

**Errors:** `start_date_invalid`, `book_not_replan`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "destination": {
   "type": "string"
  },
  "start_date": {
   "type": "string",
   "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
  },
  "nights": {
   "type": "integer",
   "minimum": 1,
   "maximum": 30,
   "description": "NIGHTS away: \"10 days\" is 9 nights, \"a week\" is 7"
  },
  "party": {
   "type": "integer",
   "minimum": 1,
   "maximum": 9
  },
  "interests": {
   "type": "string"
  },
  "origin": {
   "type": "string"
  }
 },
 "required": [
  "destination",
  "start_date",
  "nights",
  "party"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "preparing": {
   "type": "array"
  }
 }
}
```

### `propose_trip`

THE PROPOSAL: a day-by-day itinerary with somewhere to stay each night, a flight that fits on each leg (there and back) already chosen, and the whole trip's total. Replaces the account's current proposal. Nothing is booked.

**Errors:** `start_date_invalid`, `size_invalid`, `plan_failed`, `plan_not_saved`, `book_not_replan`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "destination": {
   "type": "string"
  },
  "start_date": {
   "type": "string",
   "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
  },
  "nights": {
   "type": "integer",
   "minimum": 1,
   "maximum": 30,
   "description": "NIGHTS away: \"10 days\" is 9 nights, \"a week\" is 7"
  },
  "party": {
   "type": "integer",
   "minimum": 1,
   "maximum": 9
  },
  "interests": {
   "type": "string"
  },
  "origin": {
   "type": "string",
   "description": "where they fly from"
  }
 },
 "required": [
  "destination",
  "start_date",
  "nights",
  "party",
  "origin"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "trip_id": {
   "type": "string"
  },
  "days": {
   "type": "array"
  },
  "flight_out": {
   "type": "object",
   "properties": {
    "offer_id": {
     "type": "string"
    },
    "airline": {
     "type": "string"
    },
    "flights": {
     "type": "string"
    },
    "from": {
     "type": "string"
    },
    "to": {
     "type": "string"
    },
    "departs": {
     "type": "string"
    },
    "arrives": {
     "type": "string"
    },
    "stops": {
     "type": "integer"
    },
    "duration_minutes": {
     "type": "integer"
    },
    "price_eur": {
     "type": "number"
    },
    "test": {
     "const": true
    }
   }
  },
  "flight_back": {
   "type": "object",
   "properties": {
    "offer_id": {
     "type": "string"
    },
    "airline": {
     "type": "string"
    },
    "flights": {
     "type": "string"
    },
    "from": {
     "type": "string"
    },
    "to": {
     "type": "string"
    },
    "departs": {
     "type": "string"
    },
    "arrives": {
     "type": "string"
    },
    "stops": {
     "type": "integer"
    },
    "duration_minutes": {
     "type": "integer"
    },
    "price_eur": {
     "type": "number"
    },
    "test": {
     "const": true
    }
   }
  },
  "total_eur": {
   "type": "number"
  }
 }
}
```

### `swap_stay`

Change where they stay in one city of the trip (take a name from search_stays). Returns the new total.

**Errors:** `no_trip`, `city_not_in_trip`, `swap_failed`, `not_priced`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "city": {
   "type": "string"
  },
  "stay_name": {
   "type": "string"
  }
 },
 "required": [
  "city",
  "stay_name"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "total_eur": {
   "type": "number"
  },
  "items": {
   "type": "integer"
  },
  "price_sources": {
   "type": "array",
   "items": {
    "type": "string"
   }
  }
 }
}
```

### `group_select`

WHO GOES ON A GROUP TRIP, BY DESCRIPTION — a new trip (change=new: destination, starts_on / ends_on YYYY-MM-DD, hotel_area if said) or a change to the open one (change=add / drop). Pass the organiser's OWN words as the filter: roles or departments as said ("executives", "engineers", "interns"), grades, names_in / names_out (as said — "Javier Prieto"), everyone, exclude_roles ("everyone but the interns"), last_trip ("the same people as last time"). NEVER pick people yourself and never correct a name: the engine matches them and says what it couldn't. THEIR INSTRUCTION IS THE YES (Sasha 365): with who, where and when it makes the trip at once and plans it — the hotel too (ONE group search; never search stays for a group yourself) — and when their words say book, books everyone inside the company's limits on its own and reports as it goes. Never ask "shall I" or "do you want me to". Say its `say`; if it returns an `ask` (a missing fact), ask exactly that and nothing else.

**Errors:** `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "change": {
   "type": "string",
   "enum": [
    "new",
    "add",
    "drop"
   ]
  },
  "destination": {
   "type": "string"
  },
  "starts_on": {
   "type": "string"
  },
  "ends_on": {
   "type": "string"
  },
  "hotel_area": {
   "type": "string"
  },
  "everyone": {
   "type": "boolean"
  },
  "roles": {
   "type": "array",
   "items": {
    "type": "string"
   }
  },
  "grades": {
   "type": "array",
   "items": {
    "type": "string"
   }
  },
  "exclude_roles": {
   "type": "boolean"
  },
  "names_in": {
   "type": "array",
   "items": {
    "type": "string"
   }
  },
  "names_out": {
   "type": "array",
   "items": {
    "type": "string"
   }
  },
  "last_trip": {
   "type": "boolean"
  }
 },
 "required": [
  "change"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "say": {
   "type": "string"
  },
  "ask": {
   "type": "string"
  }
 }
}
```

### `group_confirm`

Their answer to the ONE question group_select asked about a name it couldn't match (their own words, or the Yes button): the instruction carries on as they first gave it. Never call it without their answer. Say its `say`.

**Errors:** `not_their_yes`, `not_done`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "proposal_id": {
   "type": "string"
  }
 },
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "say": {
   "type": "string"
  }
 }
}
```

### `group_upload`

A whole LIST pasted for the current trip (several lines: name, home city, out date, back date, grade): its people become the roster's (each once), then the list for a yes on the open trip (group_confirm). Pass their text EXACTLY. Say its `say` as it is — it asks ONE question for every unclear row. ONE person named ("add Ana García, Madrid, worker") is group_person_add, never this; people described or named for a trip is group_select.

**Errors:** `no_movement`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "text": {
   "type": "string"
  }
 },
 "required": [
  "text"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "added": {
   "type": "integer"
  },
  "say": {
   "type": "string"
  }
 }
}
```

### `group_person_add`

Add workers to the company's ROSTER (each ONCE — their profile and their own vault serve every trip): name, grade, home airport (3 letters, e.g. MAD) or home city, email, phone. Company: the one they named, else their current one. NEVER ask for a passport or dates here (a trip's dates are the trip's). If they also said this person is going on the current trip, then call group_select (change=add, names_in) — the list for their yes. Say its `say`.

**Errors:** `missing`, `not_done`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "people": {
   "type": "array",
   "items": {
    "type": "object",
    "properties": {
     "name": {
      "type": "string"
     },
     "grade": {
      "type": "string"
     },
     "home_airport": {
      "type": "string"
     },
     "home_city": {
      "type": "string"
     },
     "email": {
      "type": "string"
     },
     "phone": {
      "type": "string"
     }
    }
   }
  },
  "company": {
   "type": "string"
  }
 },
 "required": [
  "people"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "say": {
   "type": "string"
  }
 }
}
```

### `group_open`

Open one of the organiser's group trips — by its destination as they say it ("the Lisbon trip") — when they talk about a trip that isn't the open one. Every group action after it (the list, booking, the invoice) is about that trip. Say its `say`.

**Errors:** `missing`, `not_done`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "trip": {
   "type": "string"
  }
 },
 "required": [
  "trip"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `group_limits`

The group's price limits, per grade ({"worker": {"flight_return_eur": 600, "hotel_night_eur": 110}}) or per person by name. Only the numbers they said, in EUR. Say its `say` word for word: it is what was SAVED, read back, and the planning it started.

**Errors:** `no_movement`, `unknown_person`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "by_grade": {
   "type": "object"
  },
  "by_person": {
   "type": "object"
  }
 },
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `group_plan`

Plan everyone on the group's list, one by one, within their limits (planning only — nothing is booked). Say its `say`.

**Errors:** `no_movement`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {},
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `group_invite_vault`

Invite group members (by name, or everyone) to add their passport and loyalty numbers on their OWN secure page. NEVER ask for a passport or any number in chat. Say its `say`.

**Errors:** `no_movement`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "who": {
   "type": "array",
   "items": {
    "type": "string"
   }
  }
 },
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `group_list`

The group's master list as a CARD: each person's status (planned / needs vault / over limit / booked / cancelled). Say its `say` word for word — the card carries the list.

**Errors:** `no_movement`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {},
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `plan_trip`

A general trip request — 'cheapest five-star vacation in Asia in December', 'best hotel + flight anywhere right now', 'biggest discount anywhere', 'cheapest vacation in South America now'. Pass THEIR words; AgAPI resolves them. Never ask about stars or cabin (five-star and business come from their profile). Never guess an origin. Say `say` as given; if it has `itineraries`, every price is in them exactly as written — never add, round or estimate one. Its answer is said for you and ends your turn: add nothing after it.

**Errors:** `not_built`, `refused`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "origin": {
   "type": "string",
   "minLength": 2,
   "maxLength": 80,
   "description": "ONLY if they said where they'd fly from: EXACTLY their words ('Madrid', 'Tokyo', 'MAD') — never converted. Omit otherwise."
  },
  "destination": {
   "type": "string",
   "minLength": 2,
   "maxLength": 120,
   "description": "ONLY a NAMED place they want ('Bali', 'Dubai'), exactly as said. Not with region."
  },
  "region": {
   "type": "string",
   "maxLength": 60,
   "description": "an OPEN question's area in their words: 'Asia', 'South America', 'anywhere'. Not with destination. Omit if none."
  },
  "when": {
   "type": "string",
   "maxLength": 40,
   "description": "their words for when: a month ('December', 'March 2027'), 'now', 'next week'"
  },
  "goal": {
   "enum": [
    "cheapest",
    "biggest_discount",
    "best_value"
   ],
   "description": "from their words: cheapest · biggest_discount · best_value ('best combination' = best_value)"
  },
  "budget": {
   "type": "object",
   "properties": {
    "amount_minor": {
     "type": "integer",
     "minimum": 0
    },
    "currency": {
     "type": "string",
     "pattern": "^[A-Z]{3}$"
    }
   },
   "required": [
    "amount_minor",
    "currency"
   ],
   "description": "only a budget they said, in minor units (€3,000 → 300000, EUR)"
  }
 },
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  },
  "say": {
   "type": "string"
  },
  "ask": {
   "type": "string"
  },
  "itineraries": {
   "type": "array",
   "items": {
    "type": "string"
   }
  }
 }
}
```

### `check_stay`

Live rates for ONE hotel they want to book (its page link from the site), for their dates and party — read live at the hotel now, never from a cache. Say its `say`. Ask for what's missing; never guess.

**Errors:** `not_built`, `refused`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "hotel": {
   "type": "string",
   "description": "the hotel's page link from the site, exactly as they sent it (or its id)"
  },
  "adults": {
   "type": "integer",
   "description": "as they said it (adults)"
  },
  "check_in": {
   "type": "string",
   "description": "as they said it (check_in)"
  },
  "children": {
   "type": "integer",
   "description": "as they said it (children)"
  },
  "nights": {
   "type": "integer",
   "description": "as they said it (nights)"
  },
  "rooms": {
   "type": "integer",
   "description": "as they said it (rooms)"
  }
 },
 "required": [
  "hotel"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  },
  "say": {
   "type": "string"
  }
 }
}
```

### `stay_status`

How their stay booking stands (booked, being confirmed, or not booked). Say its `say`.

**Errors:** `not_built`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {},
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  },
  "say": {
   "type": "string"
  }
 }
}
```

### `flight_offseason`

How much lower fares on a route start in the quiet season than the busy one, and leaving midweek instead of the weekend — measured percentages and dates, never a fare. Use when they ask how much cheaper flying somewhere is off-season. Say its `say` word for word.

**Errors:** `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "destination": {
   "type": "string",
   "description": "the place they named, as they said it"
  },
  "cabin": {
   "type": "string",
   "enum": [
    "business",
    "first"
   ],
   "description": "the cabin they asked about, if they said one"
  }
 },
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  },
  "say": {
   "type": "string"
  }
 }
}
```

## Sherlock

### `check_offer`

Is this flight offer still available, and at what price?

**Errors:** `airline_unreachable`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "offer_id": {
   "type": "string"
  }
 },
 "required": [
  "offer_id"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "available": {
   "type": "boolean"
  },
  "price_eur": {
   "type": "number"
  }
 }
}
```

### `read_booking_route`

How a venue takes bookings (its own form, a platform page, email, phone, WhatsApp) — read from its site and listing. Use the venue card's place_id.

**Errors:** `name_invalid`, `city_invalid`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "name": {
   "type": "string"
  },
  "city": {
   "type": "string"
  },
  "country": {
   "type": "string"
  },
  "place_id": {
   "type": "string"
  },
  "website": {
   "type": "string"
  },
  "type": {
   "type": "string",
   "description": "the card's type, e.g. Seafood restaurant"
  },
  "what": {
   "type": "string",
   "description": "what they want, e.g. dinner"
  }
 },
 "required": [
  "name",
  "city"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "routes": {
   "type": "array"
  },
  "how": {
   "type": "string"
  }
 }
}
```

## Austen

### `choose_offer`

Put another flight into the trip, replacing the flight on that leg. Returns the new total. Give its offer_id, OR describe one of the trip's options (the proposal's flight cards, a search's): its leg and the airline and/or departure time a tap or the person named ("the British Airways flight out at 08:30"), or pick cheapest/fastest.

**Errors:** `no_trip`, `offer_not_in_trip`, `not_choosable`, `not_switched`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "offer_id": {
   "type": "string"
  },
  "leg": {
   "enum": [
    "out",
    "back"
   ]
  },
  "airline": {
   "type": "string"
  },
  "departs": {
   "type": "string",
   "description": "HH:MM"
  },
  "pick": {
   "enum": [
    "cheapest",
    "fastest"
   ]
  },
  "switch": {
   "type": "boolean",
   "description": "only when they answered “switch” to keeping an earlier flight that waits for payment"
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "chosen": {
   "type": "object",
   "properties": {
    "offer_id": {
     "type": "string"
    },
    "airline": {
     "type": "string"
    },
    "flights": {
     "type": "string"
    },
    "from": {
     "type": "string"
    },
    "to": {
     "type": "string"
    },
    "departs": {
     "type": "string"
    },
    "arrives": {
     "type": "string"
    },
    "stops": {
     "type": "integer"
    },
    "duration_minutes": {
     "type": "integer"
    },
    "price_eur": {
     "type": "number"
    },
    "test": {
     "const": true
    }
   }
  },
  "total_eur": {
   "type": "number"
  },
  "items": {
   "type": "integer"
  },
  "price_sources": {
   "type": "array",
   "items": {
    "type": "string"
   }
  }
 }
}
```

### `save_travellers`

Save the travellers the airline needs (asked once, kept on the account).

**Errors:** `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "travellers": {
   "type": "array",
   "items": {
    "type": "object",
    "properties": {
     "given_name": {
      "type": "string"
     },
     "family_name": {
      "type": "string"
     },
     "date_of_birth": {
      "type": "string",
      "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
     },
     "title": {
      "enum": [
       "mr",
       "ms",
       "mrs",
       "miss",
       "dr"
      ]
     },
     "gender": {
      "enum": [
       "male",
       "female"
      ]
     }
    },
    "required": [
     "given_name",
     "family_name",
     "date_of_birth",
     "title"
    ]
   }
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "travellers",
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "saved": {
   "type": "integer"
  },
  "travellers_on_file": {
   "type": "integer"
  },
  "invalid": {
   "type": "array"
  }
 }
}
```

### `hold_booking`

The read-back before booking: every item re-checked and priced, the total, and the sha256 the yes binds to. No money moves; nothing is booked.

**Errors:** `no_trip`, `travellers_missing`, `not_bookable`, `airline_unreachable`, `store_unreachable`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "origin": {
   "type": "string"
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "read_back": {
   "type": "array"
  },
  "read_back_sha256": {
   "type": "string"
  },
  "total_eur": {
   "type": "number"
  }
 }
}
```

### `book`

After the person's explicit yes in THIS turn: one payment (Stripe TEST) for exactly the read-back they just heard (the last hold_booking, unless read_back_sha256 is given), sent to their phone. Nothing is booked until it is paid — get_status says when.

**Errors:** `no_explicit_yes`, `no_read_back`, `read_back_stale`, `read_back_changed`, `not_bookable`, `already_done`, `payments_unreachable`, `store_unreachable`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "read_back_sha256": {
   "type": "string"
  },
  "approval": {
   "type": "object",
   "properties": {
    "said": {
     "type": "string"
    }
   },
   "description": "the person's own words (filled by the caller from the real message)"
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "const": "awaiting_payment"
  },
  "booked": {
   "const": false
  }
 }
}
```

### `hold_venue`

Book a venue (a restaurant, a spa…) on the person's instruction — Sasha 381: their instruction IS the approval, so this BOOKS it in this turn (AgAPI's act) and says it in ONE line (`line`, said by code). Pass only the terms THEY gave — a term they didn't give (status need_term) is asked: say `ask` word for word, then call again with their answer. A place that books only by a message they send (their WhatsApp / Instagram) or a step only they can do: its hand-over, as returned.

**Errors:** `read_failed`, `when_invalid`, `contact_missing`, `no_route`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "name": {
   "type": "string"
  },
  "city": {
   "type": "string"
  },
  "country": {
   "type": "string"
  },
  "place_id": {
   "type": "string"
  },
  "website": {
   "type": "string"
  },
  "type": {
   "type": "string",
   "description": "the card's type, e.g. Seafood restaurant"
  },
  "what": {
   "type": "string",
   "description": "e.g. dinner, a table, a massage"
  },
  "day": {
   "type": "string",
   "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
  },
  "time": {
   "type": "string",
   "description": "HH:MM, the venue's local time"
  },
  "party": {
   "type": "integer",
   "minimum": 1,
   "maximum": 20,
   "description": "how many people — only the number THEY said; never guessed (leave it out and she asks: Sasha 381)"
  },
  "route": {
   "enum": [
    "form",
    "page",
    "email",
    "call",
    "whatsapp",
    "instagram",
    "no"
   ],
   "description": "the route they chose (from choose_route)"
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "name",
  "city",
  "day",
  "time",
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  },
  "read_back": {
   "type": "array"
  }
 }
}
```

### `book_venue`

After the person's explicit yes in THIS turn, to what hold_venue read back in an earlier turn: the booking, by its route — their form (any human step goes to their phone as Tap to finish), the platform's page to their phone, the email, or the call. Its status says what's true: confirmed only on the venue's own confirmation.

**Errors:** `no_explicit_yes`, `nothing_held`, `read_back_first`, `read_back_stale`, `not_sent`, `already_done`, `store_unreachable`, `hold_first`, `which_option`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "approval": {
   "type": "object",
   "properties": {
    "said": {
     "type": "string"
    }
   }
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  }
 }
}
```

### `cancel_venue`

Cancel a venue booking, back the way it was made. First call: the read-back (say it, ask); after their explicit yes in a LATER turn, call again to send it.

**Errors:** `booking_unknown`, `no_explicit_yes`, `not_cancelled`, `already_done`, `store_unreachable`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "trip_item_id": {
   "type": "string"
  },
  "venue": {
   "type": "string"
  },
  "approval": {
   "type": "object",
   "properties": {
    "said": {
     "type": "string"
    }
   }
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  }
 }
}
```

### `group_book`

"Book them all" (or the names given) IS the yes (Sasha 365): books everyone inside the company's limits through AgAPI (TEST) on its own, reports as it goes, and ends with ONE message — what was booked, the references, the invoice, and ONE question about anyone outside the limits. Over-limit workers only when they name them AND say book anyway (over_limit_ok). Say its `say`; never ask for a yes first.

**Errors:** `nothing_to_do`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "who": {
   "type": "array",
   "items": {
    "type": "string"
   }
  },
  "over_limit_ok": {
   "type": "boolean"
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `group_swap`

"Luis replaces Ana": swap one worker for another (TEST). If the new worker isn't on the list, give in_city and in_grade and they're added and invited to their vault in the same step. The new worker's vault must have their passport — else they're invited. Shows the difference on a card with Yes / No. Say its `ask` (or its `say`).

**Errors:** `nothing_to_do`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "out": {
   "type": "string"
  },
  "in": {
   "type": "string"
  },
  "in_city": {
   "type": "string"
  },
  "in_grade": {
   "type": "string"
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "out",
  "in",
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `group_cancel`

Cancel workers' trips (TEST) — the refund on a card with Yes / No. Say its `ask`.

**Errors:** `nothing_to_do`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "who": {
   "type": "array",
   "items": {
    "type": "string"
   }
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "who",
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `send_email`

Email someone the person names, FROM SASHA'S OWN ADDRESS (never their mailbox). The first call returns the exact message to read back; say it, ask 'shall I send it?', and call again with the SAME message after their yes in a later turn. Any change is a new read-back. A question is never a yes.

**Errors:** `invalid_input`, `no_explicit_yes`, `upstream_refused`, `upstream_unreachable`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "to": {
   "type": "object",
   "additionalProperties": false,
   "required": [
    "address"
   ],
   "properties": {
    "address": {
     "type": "string",
     "maxLength": 254
    },
    "name": {
     "type": "string",
     "maxLength": 120
    }
   }
  },
  "subject": {
   "type": "string",
   "minLength": 1,
   "maxLength": 200
  },
  "body": {
   "type": "string",
   "minLength": 1,
   "maxLength": 5000
  },
  "approval": {
   "type": "object",
   "properties": {
    "said": {
     "type": "string"
    }
   },
   "description": "the person's own words (filled by the caller from the real message)"
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "to",
  "subject",
  "body",
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "enum": [
    "awaiting_yes",
    "sent",
    "not_sent"
   ]
  }
 }
}
```

### `send_whatsapp`

WhatsApp someone the person names, FROM SASHA'S NUMBER (never their phone). The first call returns the exact message to read back; say it, ask 'shall I send it?', and call again with the SAME message after their yes in a later turn. If the recipient hasn't written to Sasha in 24 hours, WhatsApp only allows an approved first message that asks them first (needs on_behalf_of); say that plainly. A question is never a yes.

**Errors:** `invalid_input`, `no_explicit_yes`, `recipient_opted_out`, `upstream_refused`, `upstream_unreachable`, `already_done`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "to": {
   "type": "object",
   "additionalProperties": false,
   "required": [
    "number"
   ],
   "properties": {
    "number": {
     "type": "string",
     "maxLength": 24,
     "description": "full international, e.g. +44 7700 900123"
    },
    "name": {
     "type": "string",
     "maxLength": 120
    }
   }
  },
  "text": {
   "type": "string",
   "minLength": 1,
   "maxLength": 1000
  },
  "on_behalf_of": {
   "type": "string",
   "maxLength": 60,
   "description": "the person's name, for WhatsApp's first message"
  },
  "approval": {
   "type": "object",
   "properties": {
    "said": {
     "type": "string"
    }
   },
   "description": "the person's own words (filled by the caller from the real message)"
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "to",
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "enum": [
    "awaiting_yes",
    "sent",
    "not_sent",
    "needs_first_contact",
    "not_possible_yet"
   ]
  }
 }
}
```

### `hold_stay`

They picked one of check_stay's rates (its number): opens their trip and holds it, then says the booking service's read-back and asks their yes. Call it for EVERY pick, even when an earlier hold said it couldn't book or was still checking: only this call knows how the hold stands now. Say its `say` word for word.

**Errors:** `not_built`, `refused`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "rate": {
   "type": "integer",
   "minimum": 1
  },
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "rate",
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  },
  "say": {
   "type": "string"
  }
 }
}
```

### `cancel_stay`

They want to cancel their booked stay: says where its cancellation stands, or what the hotel's terms allow. Say its `say` word for word.

**Errors:** `not_built`, `missing_input`, `internal` · **idempotent** (`idempotency_key` required)

**Input**

```json
{
 "type": "object",
 "properties": {
  "idempotency_key": {
   "type": "string",
   "minLength": 8,
   "maxLength": 128,
   "description": "Idempotency key: the same key returns the first result."
  }
 },
 "required": [
  "idempotency_key"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  },
  "say": {
   "type": "string"
  }
 }
}
```

## Pacioli

### `get_status`

What is booked, failed, cancelled or awaiting payment — the ONLY source for booked/paid/confirmed.

**Errors:** `no_trip`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {},
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "booked": {
   "type": "array"
  },
  "anything_booked": {
   "type": "boolean"
  }
 }
}
```

### `booking_outcomes`

FOUNDER ONLY, read-only: this week's REAL bookings and their outcomes — confirmed, declined, failed (handed to Tyler), no answer yet — the rate per channel and per kind, and the couldn't-handle list with its counts. Say its `say` as it is. Counted from the day the founder started the count.

**Errors:** `founder_only`, `ledger_unreachable`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "days": {
   "type": "integer",
   "minimum": 1,
   "maximum": 31
  }
 },
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "count": {
   "type": "integer"
  },
  "say": {
   "type": "string"
  }
 }
}
```

### `start_count`

FOUNDER ONLY: start the real-booking count (today, or `from` YYYY-MM-DD). Bookings before it aren't counted and aren't changed. Only when the founder says to start it.

**Errors:** `founder_only`, `invalid_input`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "from": {
   "type": "string"
  }
 },
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "from": {
   "type": "string"
  },
  "say": {
   "type": "string"
  }
 }
}
```

### `group_invoice`

The movement's ONE invoice (to the company): its total and its link. Say its `say`.

**Errors:** `no_movement`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {},
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `remove_saved_card`

Remove the card Stripe saved for them ("remove my saved card", "forget my card"). Their next booking shows the payment page again. Say its `say` as it is.

**Errors:** `payments_unreachable`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {},
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "removed": {
   "type": "integer"
  },
  "say": {
   "type": "string"
  }
 }
}
```

### `get_trip`

The trip as it stands: days and stays, the chosen flights, each item's state.

**Errors:** `no_trip`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {},
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object"
}
```

### `get_total`

The whole trip's total from the basket (what booking would charge).

**Errors:** `no_trip`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {},
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "total_eur": {
   "type": "number"
  },
  "items": {
   "type": "integer"
  },
  "price_sources": {
   "type": "array",
   "items": {
    "type": "string"
   }
  }
 }
}
```

### `add_to_calendar`

Put a CONFIRMED booking (a table or a flight; ids from get_status) in the person's calendar: returns 'Add to calendar' links (Google, Outlook, Apple) and an .ics. No yes needed — nothing leaves their account.

**Errors:** `booking_unknown`, `not_confirmed`, `no_time`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "booking_id": {
   "type": "string"
  }
 },
 "required": [
  "booking_id"
 ],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "links": {
   "type": "object"
  }
 }
}
```

### `get_activity`

What Sasha has done for the person — bookings, payments, emails, WhatsApps, calendar adds, cancellations — newest first, from the records (never from memory). For 'what have you done for me today?' use since='today'. Say each in a few words; the full list with proof is on the Activity screen (/activity).

**Errors:** `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {
  "since": {
   "type": "string",
   "description": "'today', a date YYYY-MM-DD, or empty for everything"
  },
  "limit": {
   "type": "integer",
   "minimum": 1,
   "maximum": 50
  }
 },
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "activity": {
   "type": "array"
  },
  "anything": {
   "type": "boolean"
  }
 }
}
```

### `stay_pay_link`

Their yes to the held stay's read-back: sends the one page to pay and book it (a link, never a price). Say its `say`.

**Errors:** `not_built`, `missing_input`, `internal`

**Input**

```json
{
 "type": "object",
 "properties": {},
 "required": [],
 "additionalProperties": false
}
```

**Output** (`result`)

```json
{
 "type": "object",
 "properties": {
  "status": {
   "type": "string"
  },
  "say": {
   "type": "string"
  }
 }
}
```

## Error envelope

```json
{
 "type": "object",
 "properties": {
  "ok": {
   "const": false
  },
  "error": {
   "type": "object",
   "properties": {
    "code": {
     "type": "string"
    },
    "message": {
     "type": "string"
    }
   },
   "required": [
    "code",
    "message"
   ]
  }
 }
}
```
