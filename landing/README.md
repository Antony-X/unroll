# Unroll landing page

The [public landing page](https://landing.unroll-pitch.workers.dev/) introduces the product. The opening **Try it** button opens the [hosted voting app](https://tap.unroll-pitch.workers.dev/). The sample comparisons under **Use cases** run in the visitor’s browser.

From this directory, run `python -m http.server 8000 --directory public` and open [localhost](http://localhost:8000). No build is required. The Cloudflare static Worker is named `landing`. From this directory, an authenticated maintainer can publish it with `npx wrangler@4 deploy`.

## Images and type

The blue gallery backdrop is Unroll’s treatment of P. A. Martini’s public-domain engraving of the Paris Salon of 1787. The audience detail comes from William Hogarth’s <i>The Laughing Audience</i> (1733). The engraved eye examples use Wenceslaus Hollar’s public-domain work. The other illustrations come from the team’s original landing page.

The eight flower pairs are lossless WebP copies of held-out renders from the previous checkpoint and the human-updated checkpoint. Each image filename includes the prompt ID. The [gallery manifest](../docs/demo/flowers/study.json) gives the original filenames in checkpoint order and the archived judgement for all 16 prompts. [Open the blind comparison](https://antony-x.github.io/unroll/flowers.html)

The site uses Gloock for headings, Instrument Sans for body text, and Fragment Mono for code and captions. [Gloock license](public/assets/Gloock-OFL.txt) · [Instrument Sans license](public/assets/InstrumentSans-OFL.txt) · [Fragment Mono license](public/assets/FragmentMono-OFL.txt)
