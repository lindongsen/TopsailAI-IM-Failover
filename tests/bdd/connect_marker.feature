Feature: Connect marker gating across a failover
  The listener reads the connect marker once at startup: present means it does
  not log in to WeChat, absent means it does. The coordinator therefore changes
  the marker immediately before it starts or stops the listener, so a host that
  is not serving never logs in and polls the bot account the other host owns.

  Scenario: A standby host keeps the gate closed
    Given a secondary coordinator with a connect marker
    Then the connect marker is present

  Scenario: A takeover opens the gate before the listener starts
    Given a secondary coordinator with a connect marker
    And the primary has been silent for longer than the failure window
    When the coordinator takes over
    Then the connect marker is absent
    And the listener was started after the marker was removed

  Scenario: A resumed heartbeat closes the gate before the listener stops
    Given a secondary coordinator with a connect marker
    And the primary has been silent for longer than the failure window
    And the coordinator has taken over
    When a heartbeat arrives
    Then the connect marker is present
    And the listener was stopped after the marker was written

  Scenario: A failed start closes the gate again
    Given a secondary coordinator with a connect marker
    And the listener cannot start
    And the primary has been silent for longer than the failure window
    When the coordinator takes over
    Then the connect marker is present
    And the coordinator reports standby

  Scenario: A takeover restarts a listener that started with the gate closed
    Given a secondary coordinator with a connect marker
    And the listener is already running with the gate closed
    And the primary has been silent for longer than the failure window
    When the coordinator takes over
    Then the connect marker is absent
    And the listener was restarted after the marker was removed
