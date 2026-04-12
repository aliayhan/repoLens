Feature: Repository knowledge queries
  As an AI agent or developer, I want to ask natural language questions
  about a repository and receive grounded, useful answers backed by
  evidence from the codebase.

  Concept coverage measures answer quality objectively: what fraction of
  domain-relevant terms expected for a given question actually appear
  in the response. No second LLM call needed.

  Note: scenarios tagged @llm_cost call the OpenAI API and incur costs.
  Skip them with: pytest -m "not llm_cost"

  Background:
    Given the paperless-ngx repository has been ingested

  @llm_cost
  Scenario: Asking about document ingestion returns a grounded answer
    When I query "How does document ingestion work in paperless-ngx?"
    Then the query status is "OK"
    And at least 1 answer block is returned
    And each answer block has a confidence score between 0 and 100
    And the combined answer covers at least 50% of the concepts "document, consume, process"

  @llm_cost
  Scenario: Asking about email import returns email-specific knowledge
    When I query "How does paperless-ngx handle email document imports?"
    Then the query status is "OK"
    And the combined answer covers at least 50% of the concepts "email, account, import, rule"
    And at least 1 answer block references a known artifact

  @llm_cost
  Scenario: Asking about search returns search-focused knowledge
    When I query "What search capabilities does paperless-ngx provide?"
    Then the query status is "OK"
    And the combined answer covers at least 50% of the concepts "search, full-text, query, filter"

  @llm_cost
  Scenario: Asking about access control returns permissions knowledge
    When I query "How does multi-user access control work?"
    Then the query status is "OK"
    And the combined answer covers at least 50% of the concepts "permission, user, access, owner"

  @llm_cost
  Scenario: Asking about workflows returns workflow-specific knowledge
    When I query "How do customizable workflows and triggers work?"
    Then the query status is "OK"
    And the combined answer covers at least 60% of the concepts "workflow, trigger, action, document"

  @llm_cost
  Scenario: Query response always includes follow-up suggestions
    When I query "Give me an overview of paperless-ngx architecture"
    Then the query status is "OK"
    And the response includes suggested follow-up questions
