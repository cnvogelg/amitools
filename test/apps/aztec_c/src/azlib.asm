* azlib.asm - a tiny hand-written Aztec assembler module.
*
* The C name is _az_value (Aztec prefixes C symbols with an underscore).
* It follows the Aztec register convention for a function returning int:
* the result is left in D0.

	public	_az_value

_az_value:
	moveq	#42,d0
	rts

	end
