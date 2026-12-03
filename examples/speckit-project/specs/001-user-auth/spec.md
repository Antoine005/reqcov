# Feature Specification: User authentication

**Feature Branch**: `001-user-auth`
**Status**: Approved

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Sign in (Priority: P1)

A registered user signs in with an email address and a password.

**Acceptance Scenarios**:

1. **Given** a registered user, **When** they enter the right password, **Then** they are signed in.
2. **Given** a registered user, **When** they fail to sign in five times in a row, **Then** their
   account is locked.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST lock an account after five consecutive failed sign-in attempts.
- **FR-002**: System MUST reset the failed-attempt counter after a successful sign-in.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A locked account stays locked until an administrator unlocks it.
