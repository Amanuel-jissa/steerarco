(define (domain internal_report)
  (:requirements :strips :typing)
  (:types operation document)
  (:predicates (exact_approval_valid ?operation - operation)
               (modeled.document_updated ?operation - operation))
  (:action docs.overwrite
    :parameters (?operation - operation ?document - document)
    :precondition (exact_approval_valid ?operation)
    :effect (modeled.document_updated ?operation)))
