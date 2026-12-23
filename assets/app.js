/* Сайт о продаже дома — лёгкое взаимодействие без библиотек. */
(function () {
  "use strict";

  var doc = document.documentElement;
  doc.classList.add("js");

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------------------------------------------------------------------
     Шапка: тень/граница при прокрутке
     --------------------------------------------------------------------- */
  var header = document.querySelector(".site-header");
  if (header) {
    var ticking = false;
    var updateHeader = function () {
      header.classList.toggle("is-scrolled", window.scrollY > 8);
      ticking = false;
    };
    updateHeader();
    window.addEventListener(
      "scroll",
      function () {
        if (!ticking) {
          ticking = true;
          window.requestAnimationFrame(updateHeader);
        }
      },
      { passive: true }
    );
  }

  /* ---------------------------------------------------------------------
     Мобильное меню
     --------------------------------------------------------------------- */
  var navToggle = document.querySelector(".nav-toggle");
  var mobileNav = document.getElementById("mobile-nav");
  if (navToggle && mobileNav) {
    var setMenu = function (open) {
      navToggle.setAttribute("aria-expanded", open ? "true" : "false");
      navToggle.setAttribute("aria-label", open ? "Закрыть меню" : "Открыть меню");
      mobileNav.hidden = !open;
    };
    navToggle.addEventListener("click", function () {
      setMenu(navToggle.getAttribute("aria-expanded") !== "true");
    });
    mobileNav.addEventListener("click", function (event) {
      if (event.target.closest("a")) {
        setMenu(false);
      }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !mobileNav.hidden) {
        setMenu(false);
        navToggle.focus();
      }
    });
    document.addEventListener("click", function (event) {
      if (!mobileNav.hidden && header && !header.contains(event.target)) {
        setMenu(false);
      }
    });
    window.addEventListener("resize", function () {
      if (window.innerWidth > 1000 && !mobileNav.hidden) {
        setMenu(false);
      }
    });
  }

  /* ---------------------------------------------------------------------
     Плавное появление блоков при прокрутке
     --------------------------------------------------------------------- */
  var revealEls = Array.prototype.slice.call(document.querySelectorAll("[data-reveal]"));
  if (revealEls.length) {
    if (reduceMotion || !("IntersectionObserver" in window)) {
      revealEls.forEach(function (el) {
        el.classList.add("is-visible");
      });
    } else {
      var observer = new IntersectionObserver(
        function (entries, obs) {
          entries.forEach(function (entry) {
            if (entry.isIntersecting) {
              entry.target.classList.add("is-visible");
              obs.unobserve(entry.target);
            }
          });
        },
        { rootMargin: "0px 0px -7% 0px", threshold: 0.08 }
      );
      revealEls.forEach(function (el) {
        observer.observe(el);
      });
    }
  }

  /* ---------------------------------------------------------------------
     Галерея: просмотр фото
     --------------------------------------------------------------------- */
  var galleryTriggers = Array.prototype.slice.call(document.querySelectorAll("[data-lightbox]"));
  var dialog = document.getElementById("lightbox");

  if (galleryTriggers.length && dialog) {
    var lightboxImg = dialog.querySelector(".lightbox__img");
    var lightboxCaption = dialog.querySelector(".lightbox__caption");
    var lightboxCounter = dialog.querySelector(".lightbox__counter");
    var lightboxClose = dialog.querySelector(".lightbox__close");
    var lightboxPrev = dialog.querySelector(".lightbox__nav--prev");
    var lightboxNext = dialog.querySelector(".lightbox__nav--next");
    var lightboxStage = dialog.querySelector(".lightbox__stage");
    var currentIndex = 0;
    var lastFocused = null;
    var supportsDialog = typeof dialog.showModal === "function";

    var itemData = function (index) {
      var el = galleryTriggers[index];
      return {
        full: el.getAttribute("data-full") || "",
        caption: el.getAttribute("data-caption") || "",
        alt: el.getAttribute("data-alt") || ""
      };
    };

    var renderSlide = function (index) {
      var total = galleryTriggers.length;
      currentIndex = ((index % total) + total) % total;
      var data = itemData(currentIndex);
      lightboxImg.src = data.full;
      lightboxImg.alt = data.alt;
      if (lightboxCaption) {
        lightboxCaption.textContent = data.caption;
        lightboxCaption.hidden = !data.caption;
      }
      if (lightboxCounter) {
        lightboxCounter.textContent = currentIndex + 1 + " / " + total;
      }
      if (dialog.open) {
        // Заранее подгружаем соседние кадры, чтобы листалось без задержек.
        [currentIndex - 1, currentIndex + 1].forEach(function (neighbor) {
          var n = ((neighbor % total) + total) % total;
          if (n !== currentIndex) {
            var preload = new Image();
            preload.src = itemData(n).full;
          }
        });
      }
    };

    var openLightbox = function (index) {
      lastFocused = document.activeElement;
      renderSlide(index);
      dialog.showModal();
      document.body.classList.add("lightbox-open");
    };

    var closeLightbox = function () {
      if (dialog.open) {
        dialog.close();
      }
    };

    galleryTriggers.forEach(function (trigger, index) {
      trigger.addEventListener("click", function () {
        if (supportsDialog) {
          openLightbox(index);
        } else {
          var data = itemData(index);
          window.open(data.full, "_blank", "noopener");
        }
      });
    });

    if (supportsDialog) {
      if (lightboxClose) {
        lightboxClose.addEventListener("click", closeLightbox);
      }
      if (lightboxPrev) {
        lightboxPrev.addEventListener("click", function () {
          renderSlide(currentIndex - 1);
        });
      }
      if (lightboxNext) {
        lightboxNext.addEventListener("click", function () {
          renderSlide(currentIndex + 1);
        });
      }

      dialog.addEventListener("click", function (event) {
        var target = event.target;
        if (target === dialog || target === lightboxStage || target.classList.contains("lightbox__inner")) {
          closeLightbox();
        }
      });

      dialog.addEventListener("keydown", function (event) {
        if (galleryTriggers.length < 2) {
          return;
        }
        if (event.key === "ArrowLeft") {
          event.preventDefault();
          renderSlide(currentIndex - 1);
        } else if (event.key === "ArrowRight") {
          event.preventDefault();
          renderSlide(currentIndex + 1);
        }
      });

      dialog.addEventListener("close", function () {
        document.body.classList.remove("lightbox-open");
        if (lastFocused && typeof lastFocused.focus === "function") {
          lastFocused.focus();
        }
      });

      // Свайпы на телефоне
      var touchStartX = null;
      var touchStartY = null;
      lightboxStage.addEventListener(
        "touchstart",
        function (event) {
          if (event.changedTouches.length !== 1) return;
          touchStartX = event.changedTouches[0].clientX;
          touchStartY = event.changedTouches[0].clientY;
        },
        { passive: true }
      );
      lightboxStage.addEventListener(
        "touchend",
        function (event) {
          if (touchStartX === null || galleryTriggers.length < 2) {
            touchStartX = null;
            touchStartY = null;
            return;
          }
          var touch = event.changedTouches[0];
          var dx = touch.clientX - touchStartX;
          var dy = touch.clientY - touchStartY;
          if (Math.abs(dx) > 45 && Math.abs(dx) > Math.abs(dy) * 1.4) {
            renderSlide(currentIndex + (dx < 0 ? 1 : -1));
          }
          touchStartX = null;
          touchStartY = null;
        },
        { passive: true }
      );
    }
  }
})();
