---
layout: category_home
title: Events
collection: events
---

This is a page capturing Events.

<div class="explore-callout" role="region" aria-label="Interactive event exploration">
  <span class="explore-callout__label">Explore events:</span>
  <div class="explore-callout__links">
    <a class="explore-callout__link" href="{{ '/explore/' | relative_url }}">All Explore Views</a>
    {% if site.explore_map_published %}
    <a class="explore-callout__link" href="{{ '/explore/map/' | relative_url }}">Geographic Event Map</a>
    {% endif %}
    <a class="explore-callout__link" href="{{ '/explore/network/' | relative_url }}">Partner &amp; Event Network</a>
    <a class="explore-callout__link" href="{{ '/explore/timeline/' | relative_url }}">Era Timeline</a>
  </div>
</div>


