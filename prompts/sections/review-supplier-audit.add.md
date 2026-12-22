5. **Supplier-order audit**: run the dependency check and the section check below and read every
   `*Needs:*` line and supplier citation; flag upward citations, cycles, unowned prerequisites and supplier drift
   (a cited section or declaration that does not exist where it is cited, resolved as the section on
   suppliers below says). A supplier gap (`gap:<slug>`, a "must provide" line) is no contract but a
   finding, and a supplier addition the package makes is a supplier section like any other (below).
   In a design, the `gaps` entries of the plan are planned additions and no gap: review them as the
   section below says.
