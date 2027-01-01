
<section class="layout-115">
<span class="layout-19">Use cases</span>
<h1 class="layout-116">Nine moments a collector knows.</h1>
<p class="layout-117">What you have in front of you, and the tool that helps. See also the <a href="../questions/">questions collectors ask</a>.</p>
<div class="layout-118">
<a class="layout-119" href="#uc-table">At the table<span class="layout-120">3</span></a>
<a class="layout-119" href="#uc-plan">Planning and keeping<span class="layout-120">4</span></a>
<a class="layout-119" href="#uc-scripts">Scripts and assistants<span class="layout-120">2</span></a>
</div>
</section>
<section class="at-the-table layout-121" id="uc-table">
<div class="layout-122">
<h2 class="layout-105">At the table</h2>
<span class="layout-55">Sets, parts and bags in front of you.</span>
</div>
<div class="layout-123">
<article class="layout-124">
<div class="layout-127">
<h3 class="layout-39">Finish the set you started</h3>
<p class="layout-128">You built half a set years ago and do not know what is missing.</p>
<p class="layout-129">Set Inspector goes through the parts with you and lists what is missing.</p>
<div class="layout-130">
<span class="layout-49">Set Inspector</span>
</div>
<a class="layout-131" href="../workflows/#check-set-parts">Walk through Set Inspector</a>
</div>
</article>
<article class="layout-124">
<div class="layout-127">
<h3 class="layout-39">Build from your bulk</h3>
<p class="layout-128">Boxes of sorted loose parts, and several unfinished sets.</p>
<p class="layout-129">Part Runner collects the parts for many sets in one walk. Matchmaker shows which sets you can finish.</p>
<div class="layout-130">
<span class="layout-49">Part Runner</span>
<span class="layout-49">Matchmaker</span>
</div>
<a class="layout-131" href="../workflows/#part-picker">Walk through Part Runner</a>
</div>
</article>
<article class="layout-124">
<div class="layout-127">
<h3 class="layout-39">Receive a parts order</h3>
<p class="layout-128">A BrickLink order arrives.</p>
<p class="layout-129">Import it, count what comes out of the bag and give each piece to the set that needs it.</p>
<div class="layout-130">
<span class="layout-49">Orders</span>
</div>
</div>
</article>
</div>
</section>
<section class="planning-and-keeping layout-121" id="uc-plan">
<div class="layout-122">
<h2 class="layout-105">Planning and keeping</h2>
<span class="layout-55">What to buy, and one place for everything.</span>
</div>
<div class="layout-123">
<article class="layout-124">
<div class="layout-127">
<h3 class="layout-39">Decide what to buy</h3>
<p class="layout-128">Several sets are short. Which are worth finishing?</p>
<p class="layout-129">Complete sets ranks repairs by value gained per euro.</p>
<div class="layout-130">
<span class="layout-49">Wishlist</span>
<span class="layout-49">Prices</span>
<span class="layout-49">Complete sets</span>
</div>
</div>
</article>
<article class="layout-124">
<div class="layout-127">
<h3 class="layout-39">Keep it, sell it or part it out</h3>
<p class="layout-128">A copy has gaps, and you wonder what it is worth.</p>
<p class="layout-129">See what you paid and what it is worth now. Sell this copy suggests an asking price and writes the listing text.</p>
<div class="layout-130">
<span class="layout-49">Value</span>
<span class="layout-49">Sell this copy</span>
</div>
<a class="layout-131" href="../docs/tutorials/value-and-selling/">Keep it or part it out</a>
</div>
</article>
<article class="layout-124">
<div class="layout-127">
<h3 class="layout-39">Know where everything is</h3>
<p class="layout-128">A set is broken down into bags. Which box is it in?</p>
<p class="layout-129">Look up a part and see how many you have and where they are.</p>
<div class="layout-130">
<span class="layout-49">Storage</span>
</div>
</div>
</article>
<article class="layout-124">
<div class="layout-125">
<pre class="layout-133">$ brickwork import-bricktracker old/app.db --plan-only

Read-only import
Plan and summary first
Old database unchanged</pre>
</div>
<div class="layout-127">
<h3 class="layout-39">Bring your old collection over</h3>
<p class="layout-128">Your collection lives in another tracker.</p>
<p class="layout-129">The importer only reads the old database. Check the plan first, and undo the import if you want.</p>
<div class="layout-130">
<span class="layout-49">CLI</span>
</div>
<a class="layout-131" href="../docs/">Migration guide</a>
</div>
</article>
</div>
</section>
<section class="scripts-and-assistants layout-121" id="uc-scripts">
<div class="layout-122">
<h2 class="layout-105">Scripts and assistants</h2>
<span class="layout-55">The same collection, from code or a conversation.</span>
</div>
<div class="layout-123">
<article class="layout-124">
<div class="layout-125">
<div class="layout-134">
<div class="layout-64">What is stored in box 3?</div>
<div class="layout-135">Box 3 holds two instructions and the box of 2260-1 Ice Dragon Attack.</div>
<span class="layout-67">Read-only token · illustrative</span>
</div>
</div>
<div class="layout-127">
<h3 class="layout-39">Ask an assistant about your collection</h3>
<p class="layout-128">You want an answer without opening the app.</p>
<p class="layout-129">Connect it over MCP. It can only read, unless you allow more.</p>
<div class="layout-130">
<span class="layout-49">MCP</span>
</div>
<a class="layout-131" href="../docs/brickwork/mcp/">MCP guide</a>
</div>
</article>
<article class="layout-124">
<div class="layout-125">
<pre class="layout-133">$ docker compose exec brickwork \
    brickwork token create \
    --name export --scope read</pre>
</div>
<div class="layout-127">
<h3 class="layout-39">Script your collection</h3>
<p class="layout-128">You want a spreadsheet export, or sets added from a script.</p>
<p class="layout-129">Use the REST API with your own tools.</p>
<div class="layout-130">
<span class="layout-49">REST API</span>
<span class="layout-49">OpenAPI</span>
</div>
<a class="layout-131" href="../docs/developer/api-v2-reference/">API reference</a>
</div>
</article>
</div>
</section>
<section class="not-here-yet layout-69">
<div class="layout-136">
<div class="layout-137">
<span class="layout-113">Planned</span>
<span class="layout-32">Sync with BrickLink and a pile check by photo are planned and not built.</span>
</div>
<a class="layout-138" href="https://github.com/Ulef1005/brick-work/milestones">Public roadmap</a>
</div>
</section>
