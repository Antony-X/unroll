# Unroll landing page

The [public landing page](https://landing.unroll-pitch.workers.dev/) introduces the product. The opening **Try it** button opens the [hosted voting app](https://tap.unroll-pitch.workers.dev/). The sample comparisons under **How a vote reaches the model** run in the visitor’s browser.

From this directory, run `python -m http.server 8000 --directory public` and open [localhost](http://localhost:8000). No build is required. The Cloudflare static Worker is named `landing`. From this directory, an authenticated maintainer can publish it with `npx wrangler@4 deploy`.

## Images and type

The blue gallery backdrop is Unroll’s treatment of P. A. Martini’s public-domain engraving of the Paris Salon of 1787. The audience detail comes from William Hogarth’s <i>The Laughing Audience</i> (1733). The engraved eye examples use Wenceslaus Hollar’s public-domain work. The other illustrations come from the team’s original landing page.

The poppy and hydrangea pairs are lossless WebP copies of the archived renders for `test03` and `test14`. The [gallery manifest](../docs/demo/flowers/study.json) gives the original filenames in checkpoint order. Gloock and Geist are distributed under the SIL Open Font License. [Gloock license](public/assets/Gloock-OFL.txt) · [Geist license](public/assets/OFL.txt)

The original opening also uses Instrument Sans and Fragment Mono. [Instrument Sans license](public/assets/InstrumentSans-OFL.txt) · [Fragment Mono license](public/assets/FragmentMono-OFL.txt)
