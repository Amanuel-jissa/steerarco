; Object symbols must be anchored to trusted tenant/root observations at import.
; Imported :init cannot assert exact_approval_valid or trusted observed facts.
(define (problem invoice-send)
  (:domain invoice.m1_fixed_fixture)
  (:objects send - operation message - message_manifest_ref)
  (:init)
  (:goal (modeled.mail_accepted send)))
