                  "notes": "<what was checked, the sample verified, the elaboration outcome>",
                  "conditional_gaps": ["<slug>", ...]}}

  `accepted` means no finding (P1 or P2): for a package, a passing elaboration and the adversarial
  table with its values as well. Small corrections and format notes do not stop an acceptance: the
  next stage (the package stage for a design, the port for a package) applies them. A finding makes
  the verdict `needs_changes` (a fix round applies it). `conditional_gaps` (optional, with
  `accepted` only) lists the declared supplier gaps the acceptance is conditional on.
