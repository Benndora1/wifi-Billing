export const THEME_STORAGE_KEY = "wiflow-theme";

/**
 * Neutral (non-"use client") pre-hydration script executed in <head> before
 * first paint to prevent theme flashing and React hydration mismatches.
 */
export const THEME_INIT_SCRIPT = `(function(){try{var k=${JSON.stringify(THEME_STORAGE_KEY)};var s=window.localStorage.getItem(k);var p=(s==="light"||s==="dark"||s==="system")?s:"system";var m=typeof window.matchMedia==="function"&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light";var r=p==="system"?m:p;var d=document.documentElement;d.classList.toggle("dark",r==="dark");d.setAttribute("data-theme",r);d.style.colorScheme=r;}catch(e){}})();`;
