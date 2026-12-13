## Core roadmaps

A roadmap's `metadata.toml` says whether it is core, as the content repository's README sets out
under "Filing a roadmap"; where that README and this section differ, the README wins. A roadmap in
algebra, number theory, geometry, topology, analysis, probability, combinatorics or logic, or in
numerical analysis, approximation theory or combinatorial optimization, has the line `core = true`
after its topic. Every other roadmap leaves the key out: mathematical physics (lattice models of
statistical mechanics included), quantum computing, mathematical biology, finance and insurance,
economics and game theory, theoretical computer science, machine learning, statistics (spatial
statistics included), continuous optimization and control, sampling algorithms, queueing and
reliability, coding and information theory, music theory. Decide by what the roadmap builds, not by
its topic class or by the folder you compared with: a `math.PR` roadmap on queues leaves the key
out, and a `math.OC` roadmap on optimal transport or convex duality has it. Never write
`core = false`: the push gate and the content repository's topic check refuse it. A nested
roadmap has no `metadata.toml` and is core when the roadmap above it is.

Workers that choose a roadmap for themselves choose only among the core ones, so a core roadmap
without the key is passed over. A review raises a missing or misplaced key as a small correction.
