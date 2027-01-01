/* Cinematic motion for the public archive. Everything is progressive:
   without GSAP (or with reduced-motion enabled) the page is fully visible. */
(function () {
  'use strict';

  var root = document.documentElement;
  var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var gsap = window.gsap;
  var ScrollTrigger = window.ScrollTrigger;

  if (!gsap || reduced) {
    root.classList.add('twl-ready');
    return;
  }

  if (ScrollTrigger) {
    gsap.registerPlugin(ScrollTrigger);
  }

  // Release the CSS pre-animation state right before GSAP takes over.
  root.classList.add('twl-ready');

  // ---------------------------------------------------------------------------
  // Landing: hero reveal
  // ---------------------------------------------------------------------------
  var hero = document.querySelector('.hero');
  if (hero) {
    var lines = gsap.utils.toArray('.hero-line__inner');
    var fadeEls = gsap.utils.toArray('[data-hero-fade]');
    var ghost = document.querySelector('[data-hero-ghost]');
    var polaroids = gsap.utils.toArray('[data-polaroid]');

    var tl = gsap.timeline({ defaults: { ease: 'power4.out' } });

    if (ghost) {
      tl.fromTo(ghost, { autoAlpha: 0, x: 70 }, { autoAlpha: 1, x: 0, duration: 1.9, ease: 'power3.out' }, 0.1);
    }
    if (lines.length) {
      tl.fromTo(
        lines,
        { yPercent: 116, rotate: 2.5 },
        { yPercent: 0, rotate: 0, duration: 1.3, stagger: 0.13 },
        0.12
      );
    }
    if (fadeEls.length) {
      tl.fromTo(
        fadeEls,
        { y: 24, autoAlpha: 0 },
        { y: 0, autoAlpha: 1, duration: 0.95, stagger: 0.1, ease: 'power3.out' },
        0.5
      );
    }
    if (polaroids.length) {
      var finalRotations = [-3.5, 2.5, -2];
      tl.fromTo(
        polaroids,
        {
          y: 90,
          autoAlpha: 0,
          rotation: function (index) { return (finalRotations[index] || 0) + (index % 2 ? -7 : 8); }
        },
        {
          y: 0,
          autoAlpha: 1,
          rotation: function (index) { return finalRotations[index] || 0; },
          duration: 1.2,
          stagger: 0.13,
          ease: 'power3.out'
        },
        0.62
      );
    }

    // Gentle continuous drift on each Polaroid slot.
    gsap.utils.toArray('[data-polaroid-float]').forEach(function (slot, index) {
      gsap.to(slot, {
        y: index % 2 ? -10 : 10,
        rotation: index % 2 ? -1.3 : 1.4,
        duration: 3.5 + index * 0.55,
        repeat: -1,
        yoyo: true,
        ease: 'sine.inOut',
        delay: 1.9 + index * 0.25
      });
    });
  }

  // ---------------------------------------------------------------------------
  // Scroll-driven parallax
  // ---------------------------------------------------------------------------
  if (ScrollTrigger) {
    if (hero) {
      var ghostEl = document.querySelector('[data-hero-ghost]');
      if (ghostEl) {
        gsap.to(ghostEl, {
          yPercent: 18,
          ease: 'none',
          scrollTrigger: { trigger: hero, start: 'top top', end: 'bottom top', scrub: true }
        });
      }
      gsap.to('.hero__inner', {
        y: 54,
        ease: 'none',
        scrollTrigger: { trigger: hero, start: 'top top', end: 'bottom top', scrub: true }
      });
    }

    var cover = document.querySelector('[data-group-cover]');
    if (cover) {
      gsap.fromTo(
        cover,
        { scale: 1.1, autoAlpha: 0.25 },
        { scale: 1, autoAlpha: 1, duration: 1.9, ease: 'power3.out' }
      );
      gsap.to(cover, {
        yPercent: 9,
        ease: 'none',
        scrollTrigger: { trigger: '.group-hero', start: 'top top', end: 'bottom top', scrub: true }
      });
    }
  }

  // ---------------------------------------------------------------------------
  // Scroll-triggered reveals (headings, copy, cards, strips)
  // ---------------------------------------------------------------------------
  if (ScrollTrigger) {
    gsap.utils.toArray('[data-reveal]').forEach(function (el) {
      gsap.from(el, {
        y: 34,
        autoAlpha: 0,
        duration: 1,
        ease: 'power3.out',
        scrollTrigger: { trigger: el, start: 'top 90%', once: true }
      });
    });

    ScrollTrigger.batch('[data-reveal-card]', {
      start: 'top 92%',
      once: true,
      onEnter: function (batch) {
        gsap.from(batch, {
          y: 48,
          autoAlpha: 0,
          duration: 1.05,
          stagger: 0.085,
          ease: 'power3.out',
          overwrite: true
        });
      }
    });
  }

  // ---------------------------------------------------------------------------
  // Closing scene: 2027 draws itself in as the visitor scrolls
  // ---------------------------------------------------------------------------
  var closing = document.querySelector('.closing');
  var closingYear = document.querySelector('[data-closing-year]');
  if (closing && closingYear && ScrollTrigger) {
    root.classList.add('has-motion');
    gsap.fromTo(
      closingYear,
      { yPercent: 26, scale: 0.9, color: 'rgba(255,255,255,0)' },
      {
        yPercent: -3,
        scale: 1.02,
        color: 'rgba(255,255,255,1)',
        ease: 'none',
        scrollTrigger: { trigger: closing, start: 'top 92%', end: 'center 48%', scrub: true }
      }
    );
    gsap.from(closing.querySelectorAll('.closing__kicker, .closing__line, .closing__sub'), {
      y: 30,
      autoAlpha: 0,
      duration: 1.05,
      stagger: 0.12,
      ease: 'power3.out',
      scrollTrigger: { trigger: closing, start: 'top 65%', once: true }
    });
  }

  // Fonts can change layout after first paint; recalculate trigger positions.
  if (ScrollTrigger) {
    window.addEventListener('load', function () {
      ScrollTrigger.refresh();
    });
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(function () {
        ScrollTrigger.refresh();
      });
    }
  }
})();
