# Feature Specification: Billing

**Feature Branch**: `002-billing`
**Status**: Approved

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Invoice a customer (Priority: P1)

An operator creates an invoice from the line items of an order.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST compute an invoice total as the sum of its line items.
- **FR-002**: System MUST reject an invoice without any line item.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: An invoice total is always rounded to the cent.
