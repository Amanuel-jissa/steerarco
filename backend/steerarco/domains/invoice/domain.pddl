; Trusted execution contracts are in manifest(); PDDL effects are predictions.
(define (domain invoice.m1_fixed_fixture)
  (:requirements :strips :typing)
  (:types operation message_manifest_ref)
  (:predicates (exact_approval_valid ?operation - operation)
               (modeled.mail_accepted ?operation - operation))
  (:action mail.send
    :parameters (?operation - operation ?message - message_manifest_ref)
    :precondition (exact_approval_valid ?operation)
    :effect (modeled.mail_accepted ?operation)))
