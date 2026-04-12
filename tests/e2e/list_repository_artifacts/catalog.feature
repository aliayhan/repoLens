Feature: Artifact catalog navigation
  As a developer integrating with an unfamiliar codebase
  I want to browse the repository knowledge catalog
  So that I know what structured knowledge exists before diving into code

  Background:
    Given the paperless-ngx repository has been ingested

  Scenario: Catalog contains all required artifact types
    When I list all artifacts
    Then the catalog has at least 1 artifact of type "FEATURE"
    And the catalog has at least 1 artifact of type "ARCHITECTURE"
    And the catalog has at least 1 artifact of type "FLOW"

  Scenario: Every catalog entry has required metadata fields
    When I list all artifacts
    Then every artifact has a non-empty "title"
    And every artifact has a non-empty "summary"
    And every artifact has a confidence between 0 and 100
    And every artifact has a "provenance_class"

  Scenario: Filtering by FEATURE type returns only feature artifacts
    When I list artifacts filtered by type "FEATURE"
    Then all returned artifacts have type "FEATURE"
    And at least 3 artifacts are returned

  Scenario: Filtering by ARCHITECTURE type returns only architecture artifacts
    When I list artifacts filtered by type "ARCHITECTURE"
    Then all returned artifacts have type "ARCHITECTURE"
    And at least 2 artifacts are returned

  Scenario: Default listing excludes the repo summary
    When I list all artifacts
    Then no artifact has type "REPO_SUMMARY"

  Scenario: Repository summary is accessible by direct ID
    When I fetch the REPO_SUMMARY artifact
    Then the fetch status is 200
    And the artifact has type "REPO_SUMMARY"
    And the artifact title contains "Paperless"
