# BuildPAT Product Specification

## Product promise
An owner-side construction companion that understands one building project deeply and helps the owner make evidence-based decisions about cost, time, quality, materials and communication.

## User roles
- Owner: full control of their project, private finances, conversations and invitations.
- Engineer: can be invited to update assigned site activities, measurements and inspection records.
- Contractor: can submit progress, material requests, quotations and bills, but cannot approve their own submissions or see owner-private notes.
- BuildPAT admin: operational support with audited, least-privilege access.

## Core product modules
1. Project setup: building type, location, built-up area, floors, scope, budget, target date, drawings and contract model.
2. Owner consultant: answers using project facts and retrieved, versioned construction references; cites document title/page when possible.
3. Cost guardian: BOQ arithmetic, quote comparison, rate basis, variation tracking, payment history and evidence checklist.
4. Schedule guardian: baseline milestones, actual dates, dependencies, progress evidence, critical path and forecast range.
5. Quality guardian: inspection checklists, dated photos, hold points, observations, severity and engineer sign-off.
6. Material guardian: purchase orders, delivery, stock, issue, theoretical consumption and wastage variance.
7. Document intelligence: drawing/specification/contract/BOQ/invoice extraction with versioning and provenance.
8. Owner voice: speech-to-text and text-to-speech with Tamil and English support; voice output must read citations and uncertainty clearly.
9. Decision log: options, estimated cost/time/quality effects, decision maker, date and approval evidence.
10. Alerts: overdue activity, cost variance, missing inspection, expiring quote and unapproved variation.

## Non-negotiable trust rules
- Never invent quantities, prices, progress, code clauses or site observations.
- Mark every value as recorded, calculated, externally sourced, estimated or unknown.
- Show date, location, source, unit, inclusions/exclusions and GST/tax basis for rates.
- A photo can flag visible anomalies but cannot establish concealed reinforcement, concrete strength or structural adequacy.
- A drawing mismatch is a request for qualified review, not an instruction to alter construction.
- Payment guidance is a checklist and discrepancy analysis; final release remains the owner's decision under the contract.
- Ask for missing information rather than manufacture certainty.

## India / Tamil Nadu localisation
- Support INR, metric units, Tamil and English.
- Rate intelligence must be locality- and date-aware. Tamil Nadu Schedule of Rates is a useful benchmark, not a guaranteed private-market quote; account for location, specification, transport, labour, taxes, contractor margin and market date.
- Store source documents and effective dates. Do not hard-code a single statewide rate as current truth.
- Support GST invoice fields and contract-specific retention, advance, deductions and variation rules only after professional validation.

## MVP acceptance criteria
- User can register/login and only access their own projects.
- Owner can create a project and record BOQ and milestones.
- BOQ arithmetic endpoint correctly detects total mismatch and negative/invalid quantities.
- Schedule endpoint identifies overdue milestones and missing baseline dates without inventing a completion forecast.
- Chat receives project context, retrieves uploaded document snippets, calls deterministic tools only when relevant, and states limitations.
- If Ollama is unavailable, the API returns a helpful model-unavailable response; it must not silently call a hosted model.
