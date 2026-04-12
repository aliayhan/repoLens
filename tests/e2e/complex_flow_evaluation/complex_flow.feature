Feature: Complex flow evaluation — offline benchmark
  As a system evaluator
  I want to assess the RAG system against expert-authored ground-truth answers
  So I can objectively measure whether the system delivers real architectural knowledge

  These scenarios simulate what an AI agent would ask about the codebase.
  Expected answers were written from direct source code inspection (expected/EXPECTED-ANSWER.md)
  and serve as the benchmark — without the test pretending to know the answer upfront.

  Evaluation is split into three explicit dimensions:
    1. Retrieval quality  — did the right artifacts get retrieved?
    2. Answer quality     — is the answer semantically accurate and complete?
    3. Overall verdict    — did the system deliver useful knowledge?

  Note: all scenarios are @llm_cost (embedding + chat completion calls).
  Skip with: pytest -m "not llm_cost"

  Background:
    Given the paperless-ngx repository has been ingested

  @llm_cost
  Scenario: Document consumption pipeline — retrieval quality
    When I query the RAG about "Walk me through the full document consumption pipeline in paperless-ngx, from when a file enters the system to when it is stored and indexed."
    Then the retrieval includes at least 1 artifact of type "FLOW"
    And the retrieval includes at least 1 artifact of type "ARCHITECTURE"
    And the retrieval noise ratio is below 50%

  @llm_cost
  Scenario: Document consumption pipeline — answer quality
    When I query the RAG about "Walk me through the full document consumption pipeline in paperless-ngx, from when a file enters the system to when it is stored and indexed."
    Then the answer semantic similarity to the flow 1 benchmark is at least 0.60
    And the LLM judge rates the answer factual accuracy at least 3 out of 5
    And the LLM judge rates the answer completeness at least 3 out of 5
    And the LLM judge hallucination result is logged

  @llm_cost
  Scenario: Email import flow — retrieval quality
    When I query the RAG about "How does paperless-ngx import documents from email accounts? Describe the full flow from scheduled polling to document storage."
    Then the retrieval includes at least 1 artifact of type "FLOW"
    And the retrieval includes at least 1 artifact of type "FEATURE"
    And the retrieval noise ratio is below 50%

  @llm_cost
  Scenario: Email import flow — answer quality
    When I query the RAG about "How does paperless-ngx import documents from email accounts? Describe the full flow from scheduled polling to document storage."
    Then the answer semantic similarity to the flow 2 benchmark is at least 0.60
    And the LLM judge rates the answer factual accuracy at least 3 out of 5
    And the LLM judge rates the answer completeness at least 3 out of 5
    And the LLM judge hallucination result is logged
